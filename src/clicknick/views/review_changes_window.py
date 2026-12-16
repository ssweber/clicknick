"""Review Changes window: walk a folder of ladder CSVs into CLICK and show the rung diff.

This is the one window for getting ladder into CLICK. The Ladder menu opens it on any
folder of CSVs. The Workspace's Review Changes button (``clicknick-cli rung apply``)
opens it on the workspace's ``csv_output/``. Each row is a program. The card says
what the current step does, as numbered lines. The two panes under it show the rungs in CLICK
before and after the paste. A step copies either the whole program or just the rungs that
differ.

You can take or skip each difference. CLICK keeps a skipped difference as it is. The
choices, and how far each program's steps have got, belong to the program, so you can
look at rows and differences in any order.
"""

from __future__ import annotations

import json
import os
import tkinter as tk
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING, Any

import win32api
import win32con
from laddercodec import Rung

from ..connection_session import SavedProgram
from ..data.address_store import AddressStore
from ..data.data_source import CsvDataSource
from ..ladder.clipboard import (
    clipboard_sequence,
    copy_to_clipboard,
    is_click_v4,
    read_from_clipboard,
)
from ..ladder.program import (
    LegacyEncoding,
    decode_copied,
    delete_rungs,
    delete_subroutine,
    describe_legacy_encoding,
    list_csv_folder,
    paste_again,
    prepare_rungs_load,
)
from ..models.address_row import AddressRow
from ..services.copy_check import Outcome, check_copy
from ..services.nickname_staging import NicknamePlan, plan_nicknames, stage_nicknames
from ..services.review_strip import (
    ClickStep,
    First,
    Load,
    StepKind,
    click_program,
    key,
    load_label,
    rung,
)
from ..services.rung_diff import (
    IGNORE_COMMENT_SPACING,
    WORKSPACE_SOURCE,
    BundleComparison,
    BundleSources,
    DifferenceKey,
    Extra,
    MoreRungs,
    Opcode,
    PaneRow,
    PasteStep,
    ProgramChange,
    ProposedProgram,
    RungPanes,
    ShownRung,
    carry_skipped,
    click_nicknames,
    compare_bundle,
    compare_key,
    difference_markdown,
    difference_panes,
    load_bundle,
    lost_ends,
    paste_groups,
    program_panes,
    recompare,
    respaced_comments,
    rungs_above,
    step_rungs,
)
from ..utils.win32_utils import WIN32
from ..widgets.long_message import work_area
from ..widgets.tooltip import bind_tooltip
from .click_strip import ClickStrip
from .fit_text import ShortLabel
from .review_copy_check import CopyWatch, check_text, short_check_text
from .review_file_list import FileCard, FileList
from .review_notice import LayoutTimer, NoticeBar
from .review_step_card import (
    CardLine,
    CheckMark,
    StepCard,
    StepCardView,
    first_sentence,
)
from .rung_panes import KEEP_AS_IS, USE_CHANGE, PanesContent, RungPanesView

if TYPE_CHECKING:
    from .address_editor.panel import AddressPanel

# A paste of this many rungs or more can leave CLICK's editor frozen for a long time.
_SLOW_PASTE_RUNGS = 100

# When a program that CLICK has needs this many steps or more, clearing it and pasting it
# whole is likely less work. ClickNick then copies it whole, unless that paste would be slow
# (_SLOW_PASTE_RUNGS). See _copied_whole_for_steps.
_MANY_STEPS = 6

# Icons
_ICON_DONE = "✓"
_ICON_CURRENT = "▶"
_ICON_PENDING = "○"
# A program whose difference has not been shown yet
_ICON_UNREVIEWED = "●"
# Every difference of the program is skipped, so CLICK keeps what it has
_ICON_SKIPPED = "–"

_ICON_MATCHES = "="
_ICON_ONLY_IN_CLICK = "!"

# What a file's card in the list says of a program against CLICK
_CLICK_NEW = "New"
_CLICK_MATCHES = "Up to date"
# CLICK holds pastes of the program that ClickNick cannot match to this comparison
# (_unplaced)
_CLICK_UNSAVED = "Pasted, not saved"
_CLICK_ONLY = "Only in CLICK"
# The last line of a card in the list, for a file that has no comment of its own
_DESC_ONLY_IN_CLICK = "Not in this folder: delete it in CLICK, or keep it"
_DESC_NICKNAMES = "Nicknames, staged in the Address Editor for you to Sync"
# The workspace's row for the edits in the Address Editor. rung apply and tag apply stage
# the workspace's tags there.
_TAGS_NAME = "Tags"
_DESC_TAGS = "Edits in the Address Editor, to Sync before you paste"
_SYNC = "Sync"

# Card colours in the list
_BG_DONE = "#d4edda"
_BG_CURRENT = "#cce5ff"
_FG_MATCHES = "gray"
_FG_ONLY_IN_CLICK = "#a94442"
# CLICK holds some of the program's rungs in a legacy encoding, or ClickNick cannot read them
_BG_LEGACY = "#f8d7da"
_FG_LEGACY = "#842029"
# A note lists this many of a program's legacy-encoded rungs and counts the rest
_LEGACY_LISTED = 5
# The list's word for a legacy encoding (False) and for a rung it cannot read (True)
_LEGACY_LABELS = {False: "old encoding", True: "unreadable"}

_MUTED = "#586069"
# Sizes in pixels at 96 DPI. The panes get at least this height before the card's notes shrink.
_PANES_MIN = 140
# The most rungs that one fill of the panes' empty room adds at the bars (_fill_panes)
_FILL_MOST = 40
# The heading line's mark for each result of the Ctrl+C check
_CHECK_MARKS: dict[Outcome, CheckMark] = {
    Outcome.MATCH: "match",
    Outcome.DIFFERS: "differs",
    Outcome.SAME_ELSEWHERE: "elsewhere",
    Outcome.PASTED: "pasted",
    Outcome.UNKNOWN: "unknown",
}
# The list is as wide as its longest file name or grey line, up to _LIST_MOST, while the
# card and the panes keep _RIGHT_ROOMY. In a narrower window, the list shrinks first, down
# to _LIST_LEAST. Then the card and the panes shrink, down to _RIGHT_LEAST. _SASH is room
# for the divider between the list and the card.
_LIST_MOST = 300
_LIST_LEAST = 140
_RIGHT_ROOMY = 800
_RIGHT_LEAST = 660
_SASH = 8
# The smallest height of the window. _least_wide returns the smallest width.
_LEAST_HIGH = 480
# The window opens at this share of the screen's work area, and never below its smallest size
_OPEN_SHARE = 0.85
# At or below this height, a long notice shows one line, and a click shows the rest
_LOW_WINDOW = 600
_REFRESH_CHARS = 24
_SHIFT_DOWN = f"{key('Shift')}+{key('↓')}"
_PASTE_INTO_NO_RUNGS = (
    f"click the rung number {rung(1)} in the program's ladder. Then press {key('Ctrl+V')}"
)
_FILES_CHANGED = (
    "The files in the folder changed after Review Changes read them. Load still uses the rungs "
    "as read, and they are listed by their instructions. To read the files again, click Restart."
)
_FILES_GONE = (
    "The files in the folder are gone. Load still uses the rungs that Review Changes read, and "
    "they are listed by their instructions."
)
_LAST_SAVE_NUMBERS = "The rung numbers in this note are those of CLICK's last save."
_PADDED_BORDER = 92  # Windows' SM_CXPADDEDBORDER
_MORE = " (click to read the rest)"

# The Copy switch chooses what a step copies for a program that CLICK already has
_COPY_CHANGED = "Changed rungs"
_COPY_WHOLE = "Whole program"
# The button that steps through a program that is copied whole because it has many steps
_STEP_THROUGH = "Step Through"
# The option that leaves comment spacing out of the comparison
_IGNORE_SPACING = "Ignore comment spacing"
# The Options entry that shows nicknames in a copied Math formula
_SHOW_NICKNAMES = "Show nicknames in math"
# The Options entry that puts the workspace's edits back from their backup
_RESTORE_EDITS = "Restore Edits from Backup..."
# The title of the question before a paste or a delete loses a comment that ClickNick
# could not read
_COMMENT_TITLE = "Unreadable rung comment"
# The title of the question whether copied rungs are in CLICK yet
_PASTED_TITLE = "Unfinished step"
# Starts the line that says why a rung apply did not move to another row (_say_why_kept)
_KEPT_STEP = "ClickNick stays on this step because CLICK may already hold it."
# How the user skips or takes what the panes show, with the choices on their headings
_KEEP_LEFT = f"choose {KEEP_AS_IS} above the left pane"
_KEEP_RIGHT = f"choose {USE_CHANGE} above the right pane"
# How to keep CLICK's rungs, in that question about a step
_KEEP_DIFFERENCE = f"To leave CLICK's rungs as they are, click Cancel and {_KEEP_LEFT}."

# A folder's nicknames.csv gets its own row. ClickNick stages the nicknames in the Address
# Editor, and the user Syncs them from there.
_NICKNAMES_NAME = "nicknames.csv"
_STAGE = "Stage nicknames"
_COMPARED = "Compared with CLICK's last save"
_OPEN_EDITOR = "Open Address Editor"
# The pane lists this many of the nickname changes and counts the rest
_NICKNAMES_LISTED = 200

# How often to check whether the program in CLICK has changed
_WATCH_INTERVAL_MS = 1000
# How often the window looks at the clipboard's change count and the foreground window while a
# step's rungs are loaded
_STEP_WATCH_MS = 200

_FIRST_TIME_TIPS = (
    "Review Changes\n\n"
    "Each step loads rungs onto the clipboard. If CLICK does not have the program yet, the "
    "step loads the whole program. If CLICK has it, Options chooses between Copy: Changed "
    "rungs and Copy: Whole program. The bold line beside the list says what to do in CLICK. "
    "The panes under it show the rungs in CLICK now and after the paste, with the numbers "
    "that CLICK shows. The steps and the blue button that does each step are at the "
    "bottom. Work down each program in order. "
    "When a step opens, ClickNick loads its new rungs onto the clipboard. Select the rungs "
    "in CLICK and paste with Ctrl+V, or press Delete in a step that deletes rungs. To have "
    "ClickNick check your selection first, press Ctrl+C in CLICK. After a paste, wait until the rungs appear before you do anything "
    "else. A big paste can take a while, and CLICK may look frozen until it finishes.\n\n"
    f"To leave a difference out, choose {KEEP_AS_IS} above the left pane, or click the rung's "
    "number "
    "in a pane. CLICK keeps what it has there. Alt+Down and Alt+Up (or F7 and Shift+F7) "
    "go through every difference, program by program.\n\n"
    "Subroutines come before main. Create each one in CLICK (New Subroutine does this "
    "for you), then paste into it."
)


def _tips_seen_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return base / "ClickNick" / "guided_paste_popup_seen"


def _preferences_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return base / "ClickNick" / "guided-paste.json"


def _read_preferences() -> dict[str, Any]:
    """Return what the user chose in earlier Review Changes windows, or nothing if unreadable."""
    try:
        payload = json.loads(_preferences_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _save_preferences(**values: Any) -> None:
    """Save *values* in the preferences file, and keep the other values in it."""
    path = _preferences_path()
    staging = path.with_suffix(".json.staging")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {**_read_preferences(), **values}
        staging.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        staging.replace(path)
    except OSError:
        pass  # The choice still holds for this window


def _read_copy_whole() -> bool:
    """Return True if the user chose to copy whole programs. The default is changed rungs."""
    return _read_preferences().get("copy_whole_program") is True


def _save_copy_whole(whole: bool) -> None:
    """Remember the user's Copy setting for the next Review Changes window."""
    _save_preferences(copy_whole_program=whole)


def _compared(
    rungs: Sequence[Rung] | None, *, ignore_spacing: bool = False
) -> list[Hashable] | None:
    """Return the ``compare_key`` of each of *rungs*, or None if *rungs* is None."""
    if rungs is None:
        return None
    return [compare_key(rung, ignore_spacing=ignore_spacing) for rung in rungs]


def _last_number(change: ProgramChange) -> int:
    """Return the largest rung number that the panes can show for *change*.

    The place for a new empty rung can follow CLICK's last rung, so it counts one more.
    """
    return change.most_rungs + 1


def _left_side(
    panes: RungPanes, change: Callable[[ShownRung], ShownRung], *, after: bool = True
) -> RungPanes:
    """Return *panes* with *change* made to each rung of the first pane.

    If *after* is False, the second pane is left empty.
    """
    return RungPanes(
        tuple(
            PaneRow(tuple(change(rung) for rung in row.now), row.after if after else ())
            for row in panes.rows
        )
    )


def _rungs_in_click(numbers: Sequence[int]) -> str:
    """Name rungs by the numbers CLICK shows: ``rung 5`` or ``rungs 5 to 7``."""
    if len(numbers) == 1:
        return f"rung {numbers[0]}"
    return f"rungs {numbers[0]} to {numbers[-1]}"


def _select(first: int, last: int | None) -> str:
    """Say how to select CLICK's rungs *first* to *last*, with the numbers and keys in boxes.

    The text follows "In CLICK, ". *last* is None for every rung down to the end of the
    program. A click on a rung's number selects the rung. If the user only clicks into the
    rung's logic, CLICK inserts a paste above the rung and keeps the rung.
    """
    if first == last:
        return f"click the rung number {rung(first)} to select the rung"
    until = "the last rung" if last is None else f"rung {rung(last)}"
    return f"click the rung number {rung(first)}. Then press {_SHIFT_DOWN} until {until} is selected too"


def _new_empty_rung(step: PasteStep) -> int:
    """Return the number of the empty rung that the user adds in CLICK for *step*."""
    return step.last + 1 if step.above is None else step.above


def _offers_check(step: PasteStep) -> bool:
    """Return whether the card of *step* asks the user to check the selection with Ctrl+C.

    A paste into a program with no rungs has no rung to select.
    """
    return bool(step.over or step.delete or step.above is not None or step.last)


def _select_line(step: PasteStep) -> str:
    """Say how to select the rungs of *step* in CLICK, or how to add the empty rung to paste over.

    After the Insert box, the text says to click the new rung's number, so that the paste
    replaces that rung.
    """
    numbers = step.over or step.delete
    if numbers:
        return f"In CLICK, {_select(numbers[0], numbers[-1])}."
    at, where = (step.last, "After") if step.above is None else (step.above, "Before")
    return (
        f"In CLICK, click the rung number {rung(at)} and press {key('Insert')}. Choose Rung and "
        f"{where} Cursor, set How Many to 1, and click OK. Then click the new empty rung's "
        f"number, {rung(_new_empty_rung(step))}."
    )


def _check_line(step: PasteStep) -> str:
    """Say that the user can press Ctrl+C in CLICK, and what ClickNick checks then."""
    if step.over or step.delete:
        what = "the copy against the red rungs in the left pane"
    else:
        what = "that the copy is one empty rung"
    return f"To check the selection first, press {key('Ctrl+C')}. ClickNick checks {what}."


def _act_line(step: PasteStep) -> str:
    """Say to paste or delete in CLICK once the selection matches.

    If the user repeats a paste or a delete of several rungs, the selection can hold rungs that
    the step does not name. A plain delete step has no copy, so only the check warns a user who
    repeats it. So these texts say not to go on if the selection does not match.
    """
    if step.delete:
        return (
            "If the selection does not match, do not delete. The delete may already be done. "
            f"If it matches, press {key('Delete')}."
        )
    if len(step.over) > 1:
        return (
            "If the selection does not match, do not paste. The paste may already be in CLICK. "
            f"If it matches, press {key('Ctrl+V')} to paste over all {len(step.over)} rungs."
        )
    if step.over:
        return f"When the selection matches, press {key('Ctrl+V')} to paste over the rung."
    if _offers_check(step):
        return f"When the selection matches, press {key('Ctrl+V')} to paste over the empty rung."
    return f"In CLICK, {_PASTE_INTO_NO_RUNGS}."


def _fault(found: Sequence[LegacyEncoding]) -> str:
    """Return what is wrong with CLICK's copy, as a phrase that follows "CLICK's copy"."""
    if all(item.unreadable for item in found):
        return "cannot be read"
    if any(item.unreadable for item in found):
        return "cannot be read or has an old encoding"
    return "has an old encoding"


def _finding(item: LegacyEncoding) -> str:
    """Return the finding as ``Math H70000: it is stored as ...``.

    If the item names no instruction and no token, return its detail alone.
    """
    what = " ".join(part for part in (item.instruction, item.token) if part)
    return f"{what}: {item.detail}" if what else item.detail


def _listed_rungs(rungs: Sequence[int]) -> str:
    """Return rung numbers as ``2, 5 to 7``, with each run of consecutive rungs shortened."""
    return ", ".join(
        str(run[0]) if len(run) == 1 else f"{run[0]} to {run[-1]}" for run in paste_groups(rungs)
    )


def _named_rungs(rungs: Sequence[int | None]) -> str:
    """Return the numbered rungs in *rungs* as ``rung 5`` or ``rungs 2, 5 to 7``."""
    numbers = sorted({rung for rung in rungs if rung is not None})
    return f"rung {numbers[0]}" if len(numbers) == 1 else f"rungs {_listed_rungs(numbers)}"


def _legacy_note(change: ProgramChange, *, instead: str = "") -> str:
    """Say which of CLICK's rungs hold a legacy encoding or cannot be read, and what to do.

    ClickNick does not paste a program that exists only in CLICK. Its note uses
    *instead*, which says what happens to the program, in place of the advice to paste
    again.
    """
    if not change.legacy:
        return ""
    fault = _fault(change.legacy)
    rungs = sorted({item.rung for item in change.legacy if item.rung is not None})
    if not rungs or any(item.rung is None for item in change.legacy):
        head, again = f"CLICK's copy {fault}.", "Paste the whole program again."
    elif len(rungs) == 1:
        head, again = f"CLICK's copy of rung {rungs[0]} {fault}.", "Paste it again."
    else:
        head, again = f"CLICK's copy of rungs {_listed_rungs(rungs)} {fault}.", "Paste them again."
    if change.unreadable:
        again = "Paste the whole program again."
    if instead:
        again = instead
    lines = [
        f"  {describe_legacy_encoding(item, program=False)}"
        for item in change.legacy[:_LEGACY_LISTED]
    ]
    if len(change.legacy) > _LEGACY_LISTED:
        lines.append(f"  ...and {len(change.legacy) - _LEGACY_LISTED} more")
    return "\n".join([f"{head} {again}", *lines])


def _placeholder_refusal(name: str, change: ProgramChange) -> str:
    """Return why the program may not be copied yet, or an empty string.

    ClickNick pastes a program whole when it cannot read all of CLICK's copy. An empty
    rung or an UNDECODED marker in the folder may stand in for one of CLICK's rungs. A
    whole paste of an empty rung would leave that rung empty in CLICK.
    ``prepare_rungs_load`` also refuses a marker, but only at the copy, and its text does
    not name the program. This function refuses before the copy.
    The text numbers the folder's rungs from 1.
    """
    empty, markers = change.empty_rungs, change.marker_rungs
    if not change.unreadable or not (empty or markers):
        return ""
    program = next((item.program for item in change.legacy if item.program), Path(name).stem)
    heads: list[tuple[int, str]] = []
    for rungs, one, many in (
        (empty, "is empty", "are empty"),
        (markers, "is an UNDECODED marker", "are UNDECODED markers"),
    ):
        if len(rungs) == 1:
            heads.append((rungs[0], f"Rung {rungs[0]} of {program} {one} in this folder."))
        elif rungs:
            heads.append(
                (rungs[0], f"Rungs {_listed_rungs(rungs)} of {program} {many} in this folder.")
            )
    # The sentence about the first of the folder's rungs comes first
    head = " ".join(text for _first, text in sorted(heads))
    unread = sorted({item.rung for item in change.legacy if item.unreadable and item.rung})
    if not unread:
        what = "ClickNick cannot read CLICK's copy of the program."
    elif len(unread) == 1:
        what = f"CLICK's rung {unread[0]} cannot be read."
    else:
        what = f"CLICK's rungs {_listed_rungs(unread)} cannot be read."
    # The paste replaces CLICK's rungs. With no rung number known, count the folder's rungs.
    one = len(unread) == 1 if unread else len(empty) + len(markers) == 1
    # With no rung number, the text says that ClickNick cannot read the whole program. "Each
    # rung that ClickNick cannot read" would then mean every rung.
    which = (
        "that ClickNick cannot read"
        if unread
        else "that an empty rung or marker in this folder stands in for"
    )
    paste = paste_again(one=one, lead="First, ", which=which, own_copy=True, save=False)
    refusal = f"{head} {what} {paste}"
    if markers:
        # The text does not offer to delete the marker. A whole paste would then delete
        # CLICK's rung.
        refusal += (
            " In this folder, replace each marker with the logic of the rung that it stands for."
        )
    return refusal


def _dropped_refusal(name: str, change: ProgramChange) -> str:
    """Return why the program may not be copied whole, or an empty string.

    ClickNick pastes a program whole when it cannot read all of CLICK's copy. If the folder
    leaves out a rung that ClickNick cannot read (``ProgramChange.dropped_unreadable``), the
    paste deletes that rung in CLICK. The folder's source may have lost the rung's marker,
    for example when the user deleted pyrung's ``undecoded()`` call.
    """
    dropped = change.dropped_unreadable
    if not dropped:
        return ""
    program = next((item.program for item in change.legacy if item.program), Path(name).stem)
    one = len(dropped) == 1
    which = f"rung {dropped[0]}" if one else f"rungs {_listed_rungs(dropped)}"
    if one:
        delete = f"To delete the rung in CLICK, {delete_rungs(dropped[0], dropped[0])}. Then save."
    else:
        # Each delete moves up the rungs below it. From the highest number down, the rungs
        # left to delete keep the numbers that the text names.
        *rest, lowest = sorted(dropped, reverse=True)
        order = f"{', '.join(str(rung) for rung in rest)} and {lowest}"
        delete = (
            "To delete those rungs in CLICK, delete one rung at a time, in this order: "
            f"rungs {order}. Click each rung's number and press Delete. Then save."
        )
    return (
        f"ClickNick cannot read CLICK's {which} of {program}, and this folder leaves "
        f"{'it' if one else 'them'} out. Copying the program whole would delete "
        f"{'that rung' if one else 'those rungs'} in CLICK. Write "
        f"{'the rung' if one else 'each rung'}'s logic where the rung was. "
        f"{paste_again(one=one, lead='Or ')} {delete}"
    )


def _unread_sentences(rungs: Sequence[int | None], owner: str, copy: str) -> list[str]:
    """Say which rungs of *owner* hold a comment that ClickNick could not read.

    *owner* names the program and where it is, such as ``main.csv in CLICK``. *copy* names
    the copy of the program, for a comment whose rung laddercodec did not name.
    """
    numbered = {rung for rung in rungs if rung is not None}
    sentences = []
    if numbered:
        comments = "comment" if len(numbered) == 1 else "comments"
        sentences.append(
            f"ClickNick could not read the {comments} on {_named_rungs(rungs)} of {owner}."
        )
    if None in rungs:
        sentences.append(
            f"ClickNick could not read a rung comment in {copy}, and it cannot tell which rung "
            "holds it."
        )
    return sentences


def _comment_question(
    name: str,
    source: str,
    erased: Sequence[int | None],
    arriving: Sequence[int | None],
    *,
    whole: bool,
) -> str:
    """Return what Review Changes asks before a paste loses comments that ClickNick could not read.

    *erased* holds CLICK's rungs whose comment the paste erases. *arriving* holds the rungs
    of *name* from *source* that arrive in CLICK without their comment. None in either
    stands for a comment whose rung laddercodec did not name. *whole* is True for a copy of
    the whole program.
    """
    paragraphs = []
    if erased:
        sentences = _unread_sentences(erased, f"{name} in CLICK", f"CLICK's copy of {name}")
        sentences.append(
            "When you paste, CLICK loses that comment."
            if len(set(erased)) == 1
            else "When you paste, CLICK loses those comments."
        )
        paragraphs.append(" ".join(sentences))
    if arriving:
        owner = f"{name} from {source}"
        sentences = _unread_sentences(arriving, owner, owner)
        sentences.append(
            "When you paste, that rung arrives without its comment."
            if len(set(arriving)) == 1
            else "When you paste, those rungs arrive without their comments."
        )
        paragraphs.append(" ".join(sentences))
    keep = "Click Cancel to leave CLICK as it is." if whole else _KEEP_DIFFERENCE
    paragraphs.append(f"{keep} Click OK to load the rungs anyway.")
    return "\n\n".join(paragraphs)


def _delete_question(
    name: str,
    target: str,
    erased: Sequence[int | None],
    *,
    how: str,
    keep: str,
    renamed: bool = False,
) -> str:
    """Return what Review Changes asks before the user deletes rungs with an unread comment.

    *target* names what the user deletes in CLICK. *how* says how to delete it, and follows
    "In CLICK, " in the last line. *erased* holds the rungs among them whose comment
    ClickNick could not read. None stands for one whose rung laddercodec did not name.
    *keep* says how to keep CLICK's rungs. If *renamed* is True, the user deletes a whole
    program, which may have been renamed.
    """
    one = len(set(erased)) == 1
    moved = "that rung" if one else "those rungs"
    if renamed:
        moved = f"renamed the program or moved {moved}"
    else:
        moved = f"moved {moved}"
    copies = (
        "the copy that you paste has no comment"
        if one
        else "the copies that you paste have no comments"
    )
    sentences = [
        f"In this step, you delete {target}.",
        *_unread_sentences(erased, f"{name} in CLICK", f"CLICK's copy of {name}"),
        "That comment is lost with its rung."
        if one
        else "Those comments are lost with their rungs.",
        f"If you {moved}, {copies}.",
    ]
    return f"{' '.join(sentences)}\n\n{keep} Click OK. In CLICK, {how}. Then click Next."


def _change_label(change: ProgramChange) -> str:
    """Return how a program that CLICK already has compares with CLICK, for its card.

    The label counts the changed and removed rungs, such as "4 changed". It also says if some
    of CLICK's rungs have an old encoding or cannot be read.
    """
    changed, removed = len(change.changed), len(change.removed)
    parts = [f"{changed} changed"] if changed else []
    if removed or not changed:
        parts.append(f"{removed} removed")
    label = ", ".join(parts)
    if not change.legacy:
        return label
    kinds = {item.unreadable for item in change.legacy}
    return f"{label}, {', '.join(_LEGACY_LABELS[kind] for kind in sorted(kinds))}"


def _differences_of(change: ProgramChange) -> list[Opcode]:
    """Return the program's differences, in ``ProgramChange.differences`` order."""
    return [opcode for opcode in change.opcodes if opcode[0] != "equal"]


def _whole_replaces(rung_count: int) -> str:
    """Say that a whole paste replaces CLICK's copy, and how many rungs the program has."""
    rungs = "rung" if rung_count == 1 else "rungs"
    return f"the whole program replaces what CLICK has. The program has {rung_count} {rungs}"


def _what_skipping_keeps(change: ProgramChange, block: int, above: int) -> str:
    """Say what the skipped difference *block* leaves in CLICK, below *above* rungs."""
    _tag, i1, i2, _j1, _j2 = _differences_of(change)[block]
    if i1 == i2:
        return "Skipped: the new rungs are not added"
    return f"Skipped: CLICK keeps its {_rungs_in_click(range(above + 1, above + 1 + i2 - i1))}"


def _named_addresses(rows: Mapping[int, AddressRow]) -> dict[str, str]:
    """Return the nickname of each row that has one, keyed as ``click_nicknames`` keys them."""
    return {row.display_address: row.nickname for row in rows.values() if row.nickname}


def _csv_files(folder: Path) -> dict[Path, tuple[int, int]]:
    """Return the time and size of each file that the window reads, to tell if one changed."""
    found = {}
    for path in [*(path for _name, path in list_csv_folder(folder)), folder / _NICKNAMES_NAME]:
        try:
            stat = path.stat()
        except OSError:
            continue  # Deleted meanwhile
        found[path] = (stat.st_mtime_ns, stat.st_size)
    return found


def _frame() -> tuple[int, int]:
    """Return the width of a window's resize border, and the height of its title bar."""
    edge = win32api.GetSystemMetrics(win32con.SM_CXSIZEFRAME) + win32api.GetSystemMetrics(
        _PADDED_BORDER
    )
    return edge, win32api.GetSystemMetrics(win32con.SM_CYCAPTION)


def _most_size(parent: tk.Misc) -> tuple[int, int]:
    """Return the largest size that fits the screen, without the taskbar and a title bar."""
    left, top, right, bottom = work_area(parent)
    edge, title = _frame()
    return right - left - 2 * edge, bottom - top - title - 2 * edge


def _open_geometry(parent: tk.Misc, least: tuple[int, int]) -> str:
    """Return the geometry that opens the window in the middle of the screen.

    The window takes _OPEN_SHARE of the largest size that fits the screen. It is never
    smaller than *least*, unless the screen is smaller.
    """
    left, top, _right, _bottom = work_area(parent)
    most_wide, most_high = _most_size(parent)
    wide = min(max(round(most_wide * _OPEN_SHARE), least[0]), most_wide)
    high = min(max(round(most_high * _OPEN_SHARE), least[1]), most_high)
    # The position is the window's outer corner. The whole window is the inside plus its border
    # and title bar. _most_size leaves room for both, so the same gap goes on each side.
    x = left + (most_wide - wide) // 2
    y = top + (most_high - high) // 2
    return f"{wide}x{high}+{x}+{y}"


def _count_rungs(count: int) -> str:
    return f"{count} rung" if count == 1 else f"{count} rungs"


def _new_rungs(count: int) -> str:
    return f"{count} new rung" if count == 1 else f"{count} new rungs"


def _step_title(step: PasteStep) -> str:
    """Return what the step does in CLICK, as the card's title."""
    if not step.rungs:
        return f"Delete {_rungs_in_click(step.delete)} in CLICK"
    if step.over:
        title = f"Replace {_rungs_in_click(step.over)} in CLICK"
        if len(step.over) == len(step.rungs) == 1:
            return title
        return f"{title} with {_new_rungs(len(step.rungs))}"
    where = "after the last rung" if step.above is None else f"above rung {step.above}"
    return f"Add {_count_rungs(len(step.rungs))} {where} in CLICK"


# CLICK's Ctrl+U dialog, and its subroutine name box
_NEW_SUB_TITLE = "New Subroutine Program"
_NEW_SUB_NAME_CONTROL = "Edit1"
_SUBROUTINE_PREFIX = "subroutines/"
# Time for CLICK to come to the front before Ctrl+U, then to open the dialog
_ACTIVATE_DELAY_MS = 100
_DIALOG_POLL_MS = 100
_DIALOG_TIMEOUT_MS = 3000


@dataclass(frozen=True)
class ProposalSource:
    """Where a window's proposal comes from, which decides what starts out taken.

    The workspace's own edits and a folder opened to load into CLICK are meant to
    replace what CLICK has. For them, every difference starts out taken. So do the
    folder's nicknames and the deletion of programs that CLICK has and the proposal
    lacks. A copy of another PLC is compared to bring some of it over. For it, the
    nicknames and those deletions start out skipped. Differences always start out taken.
    """

    label: str  # Shown as "from <label>" in the title, and in the step card
    takes_nicknames: bool = True
    deletes_only_in_click: bool = True

    @classmethod
    def of(cls, folder: Path, source_dir: Path | None) -> ProposalSource:
        """Return the source for the workspace's export if *source_dir* is given.

        Otherwise return the source for a folder that the user opened.
        """
        return cls(WORKSPACE_SOURCE if source_dir is not None else folder.name)

    @classmethod
    def other_click(cls, project: str) -> ProposalSource:
        """Return the source for what another CLICK window with *project* open last saved.

        That is a copy of another PLC.
        """
        return cls(project, takes_nicknames=False, deletes_only_in_click=False)

    @property
    def title(self) -> str:
        return f"Review Changes — from {self.label}"


class ReviewChangesWindow(tk.Toplevel):
    """A non-modal panel that walks the user through pasting ladder CSVs."""

    # ------------------------------------------------------------------
    # The folder's nicknames
    # ------------------------------------------------------------------

    def _refresh_nicknames(self) -> bool:
        """Compare the folder's nicknames with the Address Editor's data.

        Return True if the comparisons changed. It makes two comparisons: one with the
        rows as edited (what is left to stage) and one with CLICK's database (what it
        still lacks). It stores None in place of both while there is no readable
        nicknames.csv, or no data to stage the nicknames in.
        """
        store = self._get_project_store()
        rows = self._nickname_rows
        plans = (
            None
            if store is None or rows is None
            else (
                plan_nicknames(rows, store.visible_state, fields=self._nickname_fields),
                plan_nicknames(rows, store.base_state, fields=self._nickname_fields),
            )
        )
        changed = plans != self._nickname_plans
        self._nickname_plans = plans
        return changed

    def _has_tags_row(self) -> bool:
        return self._source_dir is not None

    def _refresh_tags(self) -> bool:
        """Count the rows of the store that are not synced yet, and return True if it changed."""
        store = self._get_project_store()
        count = None if store is None or not self._has_tags_row() else len(store.get_dirty_keys())
        changed = count != self._tags_unsynced
        self._tags_unsynced = count
        if self._tags_panel is not None and store is not self._tags_store:
            # The data was replaced or closed, so the sheet must not edit the old store
            self._drop_tags_sheet()
            self._show_tags_sheet(self._view_name == _TAGS_NAME)
        return changed

    # ------------------------------------------------------------------
    # Folder scanning
    # ------------------------------------------------------------------

    def _scan_folder(self) -> None:
        """Read the folder's CSVs. The window compares and copies the programs as read here.

        Later changes to the files do not reach the window until the next read.

        If the folder has since been emptied, keep what was read. A CLICK save
        regenerates the workspace and removes its ``csv_output/``.
        """
        files = _csv_files(self._folder)
        programs = load_bundle(self._folder)
        if not programs and self._programs:
            return
        self._programs = {program.name: program for program in programs}
        self._read_files = files
        self._read_at = datetime.now().strftime("%H:%M")
        self._folder_items = []
        # The workspace's tags reach CLICK through the Address Editor, so the workspace gets
        # the Tags row, and only a plain folder gets the nicknames row.
        if self._source_dir is not None:
            self._folder_items.append((_TAGS_NAME, self._source_dir, 0, _DESC_TAGS))
        nicks = self._folder / _NICKNAMES_NAME
        self._nickname_path = nicks if self._source_dir is None and nicks.exists() else None
        self._nickname_rows, self._nickname_error = None, ""
        self._nickname_fields = frozenset()
        if self._nickname_path is not None:
            source = CsvDataSource(str(nicks))
            try:
                self._nickname_rows = source.load_all_addresses()
                self._nickname_fields = source.fields
            except (OSError, ValueError) as exc:
                self._nickname_error = str(exc) or type(exc).__name__
            self._folder_items.append((_NICKNAMES_NAME, nicks, 0, _DESC_NICKNAMES))
        self._refresh_nicknames()
        self._refresh_tags()
        self._folder_items.extend(
            (program.name, program.path, program.rung_count, program.description)
            for program in programs
        )
        self._after_sources = (
            None
            if self._source_dir is None
            else BundleSources.workspace(self._source_dir, self._folder)
        )

    def _skipped_of(self, name: str) -> frozenset[DifferenceKey]:
        return self._skipped.get(name, frozenset())

    def _carry_pasted(
        self,
        name: str,
        basis: ProgramChange,
        change: ProgramChange,
    ) -> None:
        """Carry what was pasted of the program into a new comparison against the same save.

        The folder has been read again, for example after another export, and CLICK has
        not saved since the pastes. CLICK still holds the pasted rungs. ClickNick matches
        them to the new comparison only if two things hold. The new comparison has the
        same differences pasted, and those differences leave the same rungs in CLICK.
        Otherwise ClickNick cannot number the program's steps from what CLICK holds. It adds
        the program to _unplaced and copies the program whole until CLICK saves.
        """
        pasted = self._pasted.pop(name, frozenset())
        if not pasted:
            return
        carried = pasted & frozenset(change.differences)
        held = basis.merged(frozenset(basis.differences) - pasted)
        holds = change.merged(frozenset(change.differences) - carried)
        ignore = self._ignore_spacing_var.get()
        placed = not change.unreadable and _compared(held, ignore_spacing=ignore) == _compared(
            holds, ignore_spacing=ignore
        )
        if not placed:
            self._unplaced.add(name)
            return
        if carried:
            self._pasted[name] = carried

    # ------------------------------------------------------------------
    # Taking and skipping differences
    # ------------------------------------------------------------------

    def _choosable(self, name: str | None) -> ProgramChange | None:
        """Return the folder program's change if it has differences to take or skip.

        Return None for a program that ClickNick cannot read all of in CLICK. ClickNick
        pastes that program whole. A skip would keep the empty rung that ClickNick reads in
        place of the CLICK rung that it cannot read.
        """
        if name is None or name in self._only_in_click:
            return None
        change = self._changes.get(name)
        if change is None or change.unreadable or not change.differences:
            return None
        return change

    def _kept(self, name: str) -> bool:
        """Return whether a program only in CLICK is kept there rather than deleted."""
        return (name in self._flipped_in_click) == self._source.deletes_only_in_click

    def _all_skipped(self, name: str) -> bool:
        """Return whether every difference of the program is skipped, so nothing is pasted.

        Return False for a program when CLICK holds pastes of it that the comparison
        cannot place (_unplaced). ClickNick pastes that program whole, skips and all,
        until CLICK saves.
        """
        if name == _NICKNAMES_NAME:
            return self._nicknames_skipped
        if name in self._only_in_click:
            return self._kept(name)
        if name in self._unplaced or name == _TAGS_NAME:
            return False
        change = self._choosable(name)
        return change is not None and set(change.differences) <= self._skipped_of(name)

    def _still_to_do(self, name: str) -> bool:
        """Return whether CLICK's last save shows the program still to paste or to delete.

        Return False for a program that ClickNick cannot read all of in CLICK. It
        differs after every paste, so ClickNick cannot tell whether the paste landed.
        """
        if name in self._only_in_click:
            return not self._kept(name)
        change = self._changes.get(name)
        return (
            change is not None
            and change.differs
            and not change.unreadable
            and not self._all_skipped(name)
        )

    def _carry_choices(self) -> None:
        """Carry each program's choices and progress over to the new comparison.

        A program that is not in the new comparison keeps them for when it returns.
        Skips follow the differences they were made on. What was pasted stays in CLICK
        until CLICK saves (_note_saves). Until then, the pastes are placed in each new
        comparison (_carry_pasted). The first comparison after a save shows what is
        left. A program marked done that this comparison shows still to do is no longer
        done.
        """
        for name, basis in list(self._basis.items()):
            change = self._changes.get(name)
            if change is None:
                continue
            self._skipped[name] = carry_skipped(self._skipped_of(name), basis, change)
            if change != basis:
                self._carry_pasted(name, basis, change)
            self._basis[name] = change
        if self._click_compared and self._done_unchecked:
            self._done_unchecked = False
            # CLICK may not have the work: it was not pasted, was pasted into the wrong
            # program, or was deleted and then undone.
            self._done = {name for name in self._done if not self._still_to_do(name)}
        for name, rungs in list(self._selection.items()):
            change = self._changes.get(name)
            if change is None:
                continue  # Applied once there is a comparison to pick from
            del self._selection[name]
            # Paste the rungs that were asked for, not the whole program
            self._step_through.add(name)
            if name not in self._missing_in_click:
                self._skipped[name] = frozenset(change.differences) - change.blocks_holding(rungs)
                self._basis[name] = change

    def _note_saves(self, program: SavedProgram) -> None:
        """Forget what was pasted once CLICK saves, and recheck the programs marked done.

        The recheck happens at the next comparison. Only a change in CLICK's save_count
        counts as a save. The workspace is also rebuilt after a Sync or a Reload, but that
        build may fail while CLICK still holds the pastes. Ignore *program* if it has no
        session, because then nothing is connected.
        """
        if program.session is None:
            return
        if self._save_count is not None and program.save_count != self._save_count:
            self._tags_synced = False
            self._pasted.clear()
            self._unplaced.clear()
            self._done_unchecked = True
        self._save_count = program.save_count

    def _compare_with_click(self) -> None:
        """Compare the folder with the program now in CLICK and rebuild the rows.

        Programs that CLICK has and the folder lacks are listed after the folder's own
        items. Pasting cannot remove them. The user deletes each one in CLICK, or keeps it.
        """
        program = self._saved_program = self._get_saved_program()
        self._note_saves(program)
        self._before_sources = None
        self._click_nicknames = None
        if program.csv_dir is None:
            comparison = BundleComparison()
            self._compare_note = program.note
        else:
            comparison = compare_bundle(
                self._programs.values(),
                program.csv_dir,
                ignore_spacing=self._ignore_spacing_var.get(),
            )
            compared = comparison.changes or comparison.only_in_click
            self._compare_note = _COMPARED if compared else ""
        self._changes = comparison.changes
        self._only_in_click = comparison.only_in_click
        self._missing_in_click = comparison.missing_in_click
        self._click_unread = comparison.unread_comments
        self._click_compared = comparison.compared
        self._carry_choices()
        self._items = [
            *self._folder_items,
            *(
                (name, Path(name), len(change.before), _DESC_ONLY_IN_CLICK)
                for name, change in comparison.only_in_click.items()
            ),
        ]

    def _unsaved_pastes(self) -> bool:
        """Return whether CLICK holds rungs pasted from this window that it has not saved."""
        return any(self._pasted.values()) or bool(self._unplaced)

    def _forget_progress(self) -> None:
        self._pasted.clear()
        self._unplaced.clear()
        self._basis = {name: self._basis[name] for name in self._skipped if name in self._basis}

    def _forget_choices(self) -> None:
        self._skipped.clear()
        self._step_through.clear()
        self._flipped_in_click.clear()
        self._nicknames_skipped = not self._source.takes_nicknames
        self._forget_progress()

    def _can_add_subroutine(self, idx: int | None) -> bool:
        """Return whether the row is a subroutine that CLICK may not have yet.

        Two things rule this out. One is a comparison that shows CLICK's last save having
        the subroutine. The other is a record, in ClickNick's copy of CLICK's last save, of a
        comment that ClickNick could not read. The record exists, so CLICK's last save held the
        subroutine. If the project is unsaved, or ClickNick could not read CLICK's program,
        the subroutine may be missing.
        """
        if idx is None or idx >= len(self._items):
            return False
        name = self._items[idx][0]
        if not name.startswith(_SUBROUTINE_PREFIX) or name in self._unplaced:
            return False  # CLICK holds pastes into it, so it exists
        if self._unread_comments(name, None)[0]:
            return False
        return name in self._missing_in_click or not self._click_compared

    # ------------------------------------------------------------------
    # The Tags row
    # ------------------------------------------------------------------

    def _tags_label(self) -> str:
        """Return what the Tags row's card says, such as "3 rows to Sync"."""
        count = self._tags_unsynced
        if count is None:
            return "needs CLICK's database"
        if not count:
            return "Synced"
        return f"{count} {'row' if count == 1 else 'rows'} to Sync"

    def _other_work(self) -> bool:
        """Return whether a row other than Tags still has something to paste or delete."""
        return any(name != _TAGS_NAME and self._needs_paste(name) for name, *_ in self._items)

    def _tags_card(self) -> StepCard:
        """Return what the user should do on the Tags row.

        Each Next → on this row has its own command, because "action" on this row is Sync.
        """
        count = self._tags_unsynced
        if count is None:
            return StepCard(
                "Connect to the CLICK project to Sync the tags",
                _TAGS_NAME,
                self._message,
                ("The tags are edits to CLICK's database.",),
                (CardLine("to go on without them", "Next →", "skip_tags", current=True),),
            )
        if not count:
            return StepCard(
                "The tags are synced",
                _TAGS_NAME,
                self._message,
                ("CLICK's database has every edit in the Address Editor.",),
                (CardLine(button="Next →", command="skip_tags", current=True),),
            )
        rows = "row" if count == 1 else "rows"
        notes = [
            "These are the edits in the Address Editor that CLICK's database does not have "
            "yet. You can change them here or in the Address Editor."
        ]
        if self._other_work():
            notes.append("Sync before you paste, so that the pasted rungs show their nicknames.")
            skip = "to paste the rungs first. Sync before you save in CLICK."
        else:
            skip = "to leave the tags unsynced for now"
        lines = (
            CardLine(f"{count} {rows} to CLICK's database", _SYNC, "action", True, True),
            CardLine(skip, "Next →", "skip_tags"),
        )
        title = f"Sync the tags ({count} {rows})"
        return StepCard(title, _TAGS_NAME, self._message, tuple(notes), lines)

    def _skip_tags(self) -> None:
        """Go on from the Tags row without a Sync, to the next row with work or to the end."""
        for idx, (name, *_) in enumerate(self._items):
            if name != _TAGS_NAME and self._needs_paste(name):
                self._select_row(idx)
                return
        self._all_done()

    def _sync_tags(self) -> None:
        """Write the store's edits to CLICK's database, then go on to the next row.

        The window stays open after the Sync. A CLICK save must still hold the tags.
        """
        store = self._get_project_store()
        if store is None or self._sync_edits is None:
            self._say("Connect to the CLICK project to Sync the tags.")
            return
        if self._tags_panel is not None and not self._tags_panel.commit_open_cell_editor():
            self._say(
                "A cell is still being edited. Press Enter to keep the edit or Esc to cancel it, "
                "then Sync again."
            )
            return
        if store.has_errors():
            self._say(
                "Some rows have errors, so ClickNick did not Sync. Fix them, then Sync again. "
                "In the Address Editor, Show: Errors lists them."
            )
            return
        try:
            synced = self._sync_edits()
        except Exception as exc:
            self._say(f"Could not Sync the edits: {exc}")
            return
        if synced is None:
            return  # A cell in the Address Editor is still being edited, and the editor said so
        self._tags_synced = True
        self._refresh_tags()
        self._on_tags_changed()
        rows = "row" if len(synced) == 1 else "rows"
        self._say(f"Synced {len(synced)} {rows} to CLICK's database.")

    def _on_tags_changed(self) -> None:
        """Bring the Tags row up to date after an edit, a Sync or a discard."""
        self._update_highlights()
        idx = self._current_idx
        if idx is not None and self._items[idx][0] == _TAGS_NAME:
            if not self._needs_paste(_TAGS_NAME):
                self._skip_tags()
                return
            self._update_card()
        elif idx is None and self._needs_paste(_TAGS_NAME):
            self._advance_to_first_pending()
        else:
            self._update_card()

    def _show_tags_sheet(self, shown: bool) -> None:
        """Show the Address Editor's sheet on Changed in place of the panes, or the panes again.

        The sheet stays built while the user looks at other rows, and is built again only for
        another store.
        """
        if shown:
            store = self._get_project_store()
            if store is not self._tags_store:
                self._drop_tags_sheet()
            if store is not None and self._tags_panel is None:
                self._tags_panel = self._make_tags_sheet(store)
            shown = self._tags_panel is not None
        if shown and self._tags_panel is not None:
            # Filter again, so rows synced or edited since the sheet last showed come and go
            self._tags_panel.show_rows(self._tags_panel.row_filter_var.get())
        if shown == bool(self._tags_frame.winfo_manager()):
            return
        if shown:
            self._panes.pack_forget()
            self._tags_frame.pack(fill=tk.BOTH, expand=True)
        else:
            self._tags_frame.pack_forget()
            self._panes.pack(fill=tk.BOTH, expand=True)

    def _make_tags_sheet(self, store: AddressStore) -> AddressPanel:
        from .address_editor.panel import AddressPanel
        from .address_editor.view_builder import build_unified_view

        view = store.get_unified_view()
        if view is None:
            view = build_unified_view(store.visible_state)
            store.set_unified_view(view)
        panel = AddressPanel(self._tags_frame, store, section_boundaries=view.section_boundaries)
        panel.pack(fill=tk.BOTH, expand=True)
        panel.initialize_from_view(view.rows)
        panel.row_filter_var.set("changed")
        # A changed row may differ only in its Initial Value or Retentive setting, so show both.
        panel.hide_init_ret_var.set(False)
        panel._toggle_init_ret_columns()
        store.add_observer(self._on_tags_store_changed)
        self._tags_store = store
        return panel

    def _on_tags_store_changed(
        self, _sender: object = None, affected: set[int] | None = None
    ) -> None:
        """Redraw the sheet's rows that the store changed, as the Address Editor does."""
        panel = self._tags_panel
        if panel is None:
            return
        if affected is None:
            panel.refresh_from_external()
        else:
            panel.refresh_targeted(affected)

    def _drop_tags_sheet(self) -> None:
        if self._tags_store is not None:
            self._tags_store.remove_observer(self._on_tags_store_changed)
        if self._tags_panel is not None:
            self._tags_panel.destroy()
        self._tags_panel = self._tags_store = None

    def _is_nickname_step(self, idx: int | None) -> bool:
        return idx is not None and idx < len(self._items) and self._items[idx][0] == _NICKNAMES_NAME

    def _nicknames_in_click(self) -> bool:
        """Return whether CLICK's database holds every nickname that the folder sets."""
        return self._nickname_plans is not None and not self._nickname_plans[1]

    def _nicknames_staged(self) -> bool:
        """Return whether the folder's nicknames are all staged and some are not synced yet."""
        plans = self._nickname_plans
        return plans is not None and not plans[0] and bool(plans[1])

    def _nicknames_label(self) -> str:
        """Return what the nicknames card says of the nicknames against CLICK."""
        plans = self._nickname_plans
        if self._nickname_rows is None:
            label = "unreadable"
        elif plans is None:
            label = "needs CLICK's database"
        elif not plans[1]:
            return _CLICK_MATCHES
        elif plans[0]:
            label = plans[0].summary()
        else:
            label = f"{plans[1].summary()}, staged"
        return f"{label}, skipped" if self._nicknames_skipped else label

    def _describe_nicknames(self) -> str:
        """Return the pane's note for the nicknames row, with one line per field it changes."""
        plans = self._nickname_plans
        if self._nickname_rows is None:
            return f"{_NICKNAMES_NAME} could not be read: {self._nickname_error}"
        if plans is None:
            return (
                f"{_NICKNAMES_NAME} is staged in the Address Editor as edits to CLICK's "
                "database. Connect to the CLICK project to see what it changes."
            )
        to_stage, unsynced = plans
        if not unsynced:
            return f"CLICK's database has every nickname in {_NICKNAMES_NAME}."
        if to_stage:
            head = f"{_NICKNAMES_NAME} changes {to_stage.summary()} in the Address Editor:"
            plan = to_stage
        else:
            head = f"Staged in the Address Editor, not synced yet: {unsynced.summary()}"
            plan = unsynced
        return "\n".join([head, *plan.describe(_NICKNAMES_LISTED)])

    def _nicknames_card(self) -> StepCard:
        """Return what the user should do on the nicknames row."""
        plans = self._nickname_plans
        sync = 'In the Address Editor, check them under Changed and click "Sync and Close".'
        go_without = f"To go on without them, {_KEEP_LEFT}."
        notes: tuple[str, ...] = ()
        if self._nicknames_skipped:
            title, notes = "The nicknames are skipped", ("CLICK keeps its own nicknames.",)
            lines = (
                self._next_line(f"to go on. To stage the nicknames, {_KEEP_RIGHT}.", current=True),
            )
        elif self._nickname_rows is None or plans is None:
            title = "Stage the nicknames"
            if self._nickname_rows is None:
                title = f"{_NICKNAMES_NAME} could not be read"
                notes = (self._nickname_error, go_without)
            else:
                notes = (
                    "The nicknames are staged as edits to CLICK's database. Connect to the "
                    f"CLICK project. {go_without}",
                )
            lines = (
                CardLine(button=_STAGE, command="action", current=True),
                self._next_line("after the Sync", enabled=self._copied),
            )
        else:
            staged = self._nicknames_staged()
            button = _OPEN_EDITOR if staged else _STAGE
            if staged:
                title = f"Sync the staged nicknames ({plans[1].summary()})"
            else:
                title = f"Stage the nicknames: {_NICKNAMES_NAME} sets {plans[0].summary()}"
            text = "" if staged else "in the Address Editor"
            lines = (
                CardLine(
                    text,
                    button,
                    "" if self._copied else "action",
                    not self._copied,
                    not self._copied,
                ),
                CardLine(
                    f"{sync} Sync before pasting, so the pasted rungs show the names.",
                    current=self._copied,
                ),
                self._next_line("after the Sync", enabled=self._copied),
            )
        return StepCard(title, _NICKNAMES_NAME, self._message, notes, lines)

    def _has_legacy(self, name: str) -> bool:
        """Return whether some of CLICK's rungs of the program are legacy or unreadable."""
        change = self._changes.get(name)
        return change is not None and bool(change.legacy)

    def _legacy_in_step(self, name: str, step: PasteStep) -> list[LegacyEncoding]:
        """Return CLICK's rungs in a legacy encoding that *step* pastes over or deletes."""
        change = self._changes.get(name)
        if change is None or not change.legacy:
            return []
        numbers = change.numbers_at(step)
        return [item for item in change.legacy if item.rung is None or item.rung in numbers]

    def _legacy_line(self, name: str, step: PasteStep) -> str:
        """Return a note if the step's rungs in CLICK have an old encoding or cannot be read.

        The note names the rungs by the numbers that CLICK shows at the step. If ClickNick
        does not know which rungs they are, the note names none.
        """
        stale = self._legacy_in_step(name, step)
        if not stale:
            return ""
        found = " ".join(dict.fromkeys(_finding(item) for item in stale))
        saved = {item.rung for item in stale if item.rung is not None}
        named = all(item.rung is not None for item in stale)
        numbers = self._changes[name].numbers_at(step)
        of = f" of {_named_rungs([numbers[rung] for rung in saved])}" if named else ""
        line = f"CLICK's copy{of} {_fault(stale)}. {found}"
        if not step.rungs or not step.over:
            return line
        # The folder may leave the rung out, so the note does not say to paste it again
        if named:
            replaced = "that rung" if len(saved) == 1 else "those rungs"
        else:
            # No rung number is known, so name the step's rungs
            replaced = _rungs_in_click(step.over)
        return f"{line} The paste replaces {replaced}."

    def _other_legacy_note(self, name: str, step: PasteStep) -> str:
        """Return the program's note if rungs of other steps have an old encoding too.

        The rungs that the user already pasted over or deleted do not count.
        """
        change = self._changes[name]
        known = self._legacy_in_step(name, step)
        for other in self._program_steps(name):
            if self._pasted_already(name, other.block):
                known += self._legacy_in_step(name, other)
        if all(item in known for item in change.legacy):
            return ""
        return self._program_legacy_note(name, change)

    def _unread_comments(
        self, name: str, step: PasteStep | None
    ) -> tuple[Sequence[int | None], Sequence[int | None]]:
        """Return the rungs whose unread comment the copy of *step* loses.

        The first sequence holds CLICK's rungs whose comment the copy erases. The second
        holds the folder's rungs that it pastes without their comment. A whole copy (*step*
        is None) writes every rung. So it loses every comment that ``program_save`` left out
        of the program, on either side.
        """
        change = self._changes.get(name)
        if change is None:
            # A folder without main.csv is not compared. Each program is copied whole.
            return self._click_unread.get(name, ()), ()
        if step is None:
            return change.unread_comments_before, change.unread_comments_after
        return change.unread_comments_in(step)

    def _has_unread_comments(self, name: str) -> bool:
        """Return whether a whole copy of the program would lose a comment.

        ``program_save`` left that comment out, because laddercodec cannot read it. The
        comment is on one of CLICK's rungs, or on a rung in the folder.
        """
        return any(self._unread_comments(name, None))

    def _deleted_unread(self, name: str, step: PasteStep | None) -> Sequence[int | None]:
        """Return CLICK's rungs with an unread comment that the user deletes in this step.

        Three kinds of step only delete rungs in CLICK. One is a step that pastes no rungs.
        Another is a whole copy of a program with no rungs. The last is a program that is
        only in CLICK. ClickNick pastes nothing in them, so the action button asks instead.
        A program whose differences are all pasted or skipped has nothing left to delete.
        """
        if self._rest_skipped(name):
            return ()
        if name in self._only_in_click:
            change = self._only_in_click[name]
            return () if self._kept(name) else change.unread_comments_before
        if step is not None:
            return () if step.rungs else self._unread_comments(name, step)[0]
        if self._empty_whole(name, step):
            return self._unread_comments(name, None)[0]
        return ()

    def _asks_before_delete(self, name: str, step: PasteStep | None) -> bool:
        """Return whether the action button asks before the user deletes rungs in CLICK.

        It asks when one of the rungs has an unread comment, until the user clicks OK.
        """
        return not self._copied and bool(self._deleted_unread(name, step))

    def _delete_label(self, name: str, step: PasteStep | None) -> str:
        """Return the action button's text before a delete that loses an unread comment."""
        if name in self._only_in_click:
            return "Delete program…"
        if step is not None:
            return f"Delete {_rungs_in_click(step.delete)}…"
        return "Delete all rungs…"

    def _delete_line(self, name: str, step: PasteStep | None) -> str:
        """Say which unread comment the delete loses, and which button to click first."""
        numbered = [rung for rung in self._deleted_unread(name, step) if rung is not None]
        if numbered:
            comments = "comment" if len(set(numbered)) == 1 else "comments"
            what = f"CLICK's {comments} on {_named_rungs(numbered)}"
        else:
            what = f"a rung comment in CLICK's copy of {name}"
        return (
            f'ClickNick could not read {what}. Click "{self._delete_label(name, step)}" '
            "before you delete anything in CLICK"
        )

    def _delete_question(
        self, name: str, step: PasteStep | None, erased: Sequence[int | None]
    ) -> str:
        """Return the question before the user deletes the rungs of *step* in CLICK."""
        if name in self._only_in_click:
            # Only a subroutine can be only in CLICK. A folder without main.csv is not compared.
            what = f"subroutine {Path(name).stem}"
            return _delete_question(
                name,
                f"{what} in CLICK",
                erased,
                how=delete_subroutine(what),
                keep=f"To keep the program, click Cancel and {_KEEP_LEFT}.",
                renamed=True,
            )
        if step is not None:
            return _delete_question(
                name,
                f"CLICK's {_rungs_in_click(step.delete)} of {name}",
                erased,
                how=delete_rungs(step.delete[0], step.delete[-1]),
                keep=_KEEP_DIFFERENCE,
            )
        return _delete_question(
            name,
            f"every rung of {name} in CLICK",
            erased,
            how=delete_rungs(1),
            keep="Click Cancel to leave CLICK as it is.",
        )

    def _agrees_to_lose_comments(self, name: str, step: PasteStep | None) -> bool:
        """Ask before a paste or a delete loses a comment that ClickNick could not read.

        Return True if it loses none, or if the user clicks OK. Cancel is the default. Return
        False too if the step changed while the question was open, because the answer is about
        the earlier step.
        """
        place = self._place()
        if deleted := self._deleted_unread(name, step):
            question = self._delete_question(name, step, deleted)
        else:
            erased, arriving = self._unread_comments(name, step)
            if not erased and not arriving:
                return True
            question = _comment_question(
                name, self._source.label, erased, arriving, whole=step is None
            )
        agreed = self._ask(
            messagebox.askokcancel,
            _COMMENT_TITLE,
            question,
            icon=messagebox.WARNING,
            default=messagebox.CANCEL,
            parent=self,
        )
        return agreed and self._still_at(place)

    def _left_out(self, name: str) -> bool:
        """Return whether the folder's CSV of the program could not be read.

        CLICK keeps what it has for such a program.
        """
        program = self._programs.get(name)
        return program is not None and program.rungs is None

    def _left_out_names(self) -> list[str]:
        return [name for name, *_ in self._folder_items if self._left_out(name)]

    def _matches_click(self, name: str) -> bool:
        if name == _NICKNAMES_NAME:
            return self._nickname_path is not None and self._nicknames_in_click()
        if name == _TAGS_NAME:
            return not self._tags_unsynced
        if name in self._unplaced:
            return False  # CLICK holds unsaved pastes of it
        change = self._changes.get(name)
        return change is not None and not change.differs

    def _rest_skipped(self, name: str) -> bool:
        """Return whether every difference not pasted yet is skipped, leaving nothing to paste."""
        if name == _NICKNAMES_NAME:
            return self._nicknames_skipped
        if name in self._only_in_click:
            return self._kept(name)
        if name in self._unplaced:
            return False
        change = self._choosable(name)
        taken = self._skipped_of(name) | self._pasted.get(name, frozenset())
        return change is not None and set(change.differences) <= taken

    def _skipped_in(self, name: str) -> int:
        """Return how many of the program's differences are skipped."""
        change = self._choosable(name)
        return 0 if change is None else len(self._skipped_of(name) & set(change.differences))

    def _skipped_count(self) -> int:
        return sum(self._skipped_in(name) for name, *_ in self._folder_items)

    def _whole_program(self, name: str, rungs: tuple[Rung, ...]) -> list[Rung]:
        """Return the program to paste whole.

        If the program was compared with CLICK, it is what ``ProgramChange.merged`` returns.
        That is the folder's program, except where a difference is skipped or where rungs
        compare equal. CLICK's own rungs stay there. If the program was not compared, it is
        the folder's program.
        """
        change = self._changes.get(name)
        if change is None:
            return list(rungs)
        return list(change.merged(self._skipped_of(name)))

    def _copied_whole_for_steps(self, name: str) -> int:
        """Return how many steps the program would take, if that count is why it is copied whole.

        A program that CLICK has is copied whole when it needs _MANY_STEPS steps or more.
        Return zero in every other case. These are the main ones:

        - "Whole program" is on, so every program is copied whole anyway.
        - CLICK lacks the program, or holds pastes of it that ClickNick cannot match to
          this comparison (_unplaced). The program is copied whole for that reason.
        - The program keeps its steps. That happens when a step is done, the user asked to
          step through it, its paste would be slow, or CLICK holds some of its rungs in an
          old encoding. In the last case a whole paste would re-paste the rungs of skipped
          differences from ClickNick's reading of them.
        - A whole paste would lose a comment that ClickNick could not read
          (_has_unread_comments). The steps leave the equal rungs alone.
        """
        if self._copy_whole_var.get() or name in self._step_through or name in self._unplaced:
            return 0
        change = self._changes.get(name)
        if change is None or change.legacy or name in self._missing_in_click:
            return 0
        if self._has_unread_comments(name):
            return 0
        if self._pasted.get(name):
            return 0
        program = self._programs.get(name)
        # Measure the program as it would be pasted, with CLICK's rungs where a difference
        # is skipped
        if program is None or program.rungs is None:
            return 0
        if len(self._whole_program(name, program.rungs)) >= _SLOW_PASTE_RUNGS:
            return 0
        count = len(change.steps(self._skipped_of(name)))
        return count if count >= _MANY_STEPS else 0

    def _skipped_legacy(self, name: str) -> list[int]:
        """Return the numbers of CLICK's legacy-encoded rungs that a skipped difference keeps.

        ClickNick steps through such a program even under "Whole program". A whole paste
        would write these rungs back from ClickNick's reading of them.
        """
        change = self._choosable(name)
        if change is None or not change.legacy:
            return []
        skipped = self._skipped_of(name)
        every = any(item.rung is None for item in change.legacy)
        legacy = {item.rung for item in change.legacy}
        return [
            number
            for key, (_tag, i1, i2, _j1, _j2) in zip(
                change.differences, _differences_of(change), strict=True
            )
            if key in skipped
            for number in range(i1 + 1, i2 + 1)
            if every or number in legacy
        ]

    def _whole_refusal(self, name: str) -> str:
        """Return why the program may not be copied whole now, or an empty string.

        ClickNick copies the program whole while CLICK holds, or may hold, pastes of it that
        ClickNick cannot match to this comparison (_unplaced). It refuses when a skipped difference
        keeps rungs that CLICK holds in a legacy encoding.
        """
        kept = self._skipped_legacy(name) if name in self._unplaced else []
        if not kept:
            return ""
        which = f"rung {kept[0]}" if len(kept) == 1 else f"rungs {_listed_rungs(kept)}"
        return (
            f"CLICK may hold rungs of {name} that you pasted and that ClickNick did not find in "
            f"CLICK's last save. A whole paste would replace CLICK's {which} with "
            f"ClickNick's reading of the old encoding. You skipped {which} to keep CLICK's own "
            f"copy. Save in CLICK first, then step through the changed rungs. Or take the "
            f"skipped {which}."
        )

    def _stepped_change(self, name: str) -> ProgramChange | None:
        """Return the program's change if the program is stepped through, not copied whole."""
        if name in self._unplaced:
            return None  # Steps cannot be numbered from what CLICK holds, so copy it whole
        if (
            self._copy_whole_var.get()
            and not self._skipped_legacy(name)
            and not self._has_unread_comments(name)
        ):
            return None
        if self._copied_whole_for_steps(name):
            return None
        change = self._changes.get(name)
        if change is None or change.unreadable or name in self._missing_in_click:
            return None
        return change

    def _program_steps(
        self, name: str, *, pasted: frozenset[DifferenceKey] = frozenset()
    ) -> list[PasteStep]:
        change = self._stepped_change(name)
        return [] if change is None else list(change.steps(self._skipped_of(name), pasted))

    # ------------------------------------------------------------------
    # Steps
    # ------------------------------------------------------------------

    def _steps(self, name: str) -> list[PasteStep]:
        """Return what is left to do in CLICK for a program CLICK has, one difference at a time.

        Return an empty list when nothing differs, or when the whole program is pasted
        instead. The whole program is pasted in these cases:

        - The Copy switch says so.
        - The program has many steps (_copied_whole_for_steps).
        - CLICK holds pastes of it that ClickNick cannot match to this comparison.
        - CLICK lacks the program.
        - ClickNick does not know what CLICK has, or cannot read all of CLICK's copy.
        """
        return self._program_steps(name, pasted=self._pasted.get(name, frozenset()))

    def _pasted_already(self, name: str, block: int) -> bool:
        """Return whether the difference is already pasted into CLICK."""
        change = self._choosable(name)
        return change is not None and change.differences[block] in self._pasted.get(name, ())

    def _locked(self, name: str, block: int) -> bool:
        """Return whether the difference can no longer be taken or skipped."""
        if self._choosable(name) is None or name in self._done:
            return True
        return self._pasted_already(name, block)

    def _all_differences(self) -> list[tuple[str, int]]:
        """Return every difference that can be taken or skipped, program by program."""
        return [
            (name, block)
            for name, *_ in self._folder_items
            if (change := self._choosable(name)) is not None
            for block in range(len(change.differences))
        ]

    def _viewed_difference(self, differences: list[tuple[str, int]]) -> int | None:
        """Return the position of the difference being looked at in *differences*, or None."""
        if self._view_name is None:
            return None
        here = (self._view_name, self._view_block)
        return differences.index(here) if here in differences else None

    def _current_steps(self) -> list[PasteStep]:
        if self._current_idx is None:
            return []
        return self._steps(self._items[self._current_idx][0])

    def _current_step(self) -> PasteStep | None:
        """Return the current row's step, or None when the whole program is copied in one go."""
        if self._current_idx is None:
            return None
        steps = self._current_steps()
        return steps[0] if steps else None

    def _place(self) -> tuple[object, ...] | None:
        """Return the current row's name, its step, its comparison and its program.

        Two results are equal if the step and everything it comes from stayed the same
        (_still_at). Return None if no row is current.
        """
        if self._current_idx is None:
            return None
        name = self._items[self._current_idx][0]
        change = self._changes.get(name) or self._only_in_click.get(name)
        return (name, self._current_step(), change, self._programs.get(name))

    def _still_at(self, place: tuple[object, ...] | None) -> bool:
        """Return whether the window is open and still at *place*.

        A CLICK save can be compared while a question is open. It can change the step or close
        the window.
        """
        return bool(self.winfo_exists()) and self._place() == place

    def _work(self) -> tuple[object, ...] | None:
        """Return what the current step replaces in CLICK and with what.

        The result is the same after a new comparison if the step is the same. The step's
        place among the differences does not count.
        """
        if self._current_idx is None:
            return None
        name = self._items[self._current_idx][0]
        step = self._current_step()
        program = self._programs.get(name)
        rungs = () if program is None or program.rungs is None else program.rungs
        if step is None:
            return (name, None, self._whole_program(name, rungs))
        key = self._changes[name].differences[step.block]
        return (
            name,
            replace(step, block=0),
            [rungs[number - 1] for number in step.rungs if number <= len(rungs)],
            key.before,
            key.after,
        )

    # ------------------------------------------------------------------
    # Copied, and possibly pasted
    # ------------------------------------------------------------------

    @property
    def _copied(self) -> bool:
        """Whether the current step's rungs are loaded, its delete agreed to, or its nicknames staged.

        Each change of it forgets how the rungs were loaded (_opened_copy).
        """
        return self._copied_now

    @_copied.setter
    def _copied(self, copied: bool) -> None:
        self._copied_now = copied
        self._opened_copy = False
        self._seen_in_click = False
        if not copied:
            self._copy_seq = None

    def _load_unused(self) -> bool:
        """Return whether ClickNick loaded the step's rungs as it opened, and CLICK has not been
        the foreground window since while they were on the clipboard.

        The user cannot have pasted them then.
        """
        return self._opened_copy and not self._seen_in_click

    def _under_way(self) -> bool:
        """Return whether the current step is under way: copied, but not by _load_unused alone."""
        return self._copied and not self._load_unused()

    def _maybe_pasted(self) -> bool:
        """Return whether CLICK may hold the current step's work, although it is not recorded.

        The user loaded the rungs, or agreed to delete rungs, and has not clicked "Next". The
        nicknames step changes no rungs, so it does not count. Neither do rungs that ClickNick
        loaded as the step opened, until CLICK has been the foreground window with them on the
        clipboard (_load_unused).
        """
        return (
            self._under_way()
            and self._current_idx is not None
            and not self._is_nickname_step(self._current_idx)
        )

    def _pasted_question(self) -> str:
        """Return the question whether the current step's work is in CLICK yet."""
        name = self._items[self._current_idx or 0][0]
        step = self._current_step()
        if self._deleted_unread(name, step):
            if step is not None:
                what = f"{_rungs_in_click(step.delete)} of {name}"
                them = "them" if len(step.delete) > 1 else "it"
            elif name in self._only_in_click:
                what, them = name, "it"
            else:
                what, them = f"every rung of {name}", "them"
            asked = f"This step deletes {what}. Have you deleted {them} in CLICK?"
            undone = "the delete"
        else:
            what = name if step is None else f"{_count_rungs(len(step.rungs))} of {name}"
            them = "them" if step is not None and len(step.rungs) > 1 else "it"
            asked = f"This step pastes {what}. Have you pasted {them} into CLICK?"
            undone = "the paste"
        return (
            f"{asked}\n\n"
            'Click Yes to finish the step, the same as "Next". '
            f"Click No if you have not done {undone}, or if you undid it. "
            "If you are not sure, click Cancel and look at the program in CLICK."
        )

    def _settle_copy(self, *, stay: bool = False) -> bool:
        """Ask whether the current step's work is in CLICK, before the window leaves the step.

        A step that is done twice can erase good rungs, so ClickNick does not forget a copy on
        its own. Yes finishes the step, the same as "Next". If *stay* is set, Yes records the
        step and the row stays current. No starts the step over. Return True after either
        answer, and at once if nothing was copied. Return False after Cancel, or if the step
        changed while the question was open. Nothing changes then.
        """
        if not self._maybe_pasted():
            return True
        place = self._place()
        answer = self._ask(
            messagebox.askyesnocancel,
            _PASTED_TITLE,
            self._pasted_question(),
            icon=messagebox.WARNING,
            default=messagebox.CANCEL,
            parent=self,
        )
        if answer is None or not self._still_at(place) or not self._copied:
            return False
        step = self._current_step()
        if answer and not (stay and step is not None):
            self._on_action()  # The button says "Next"
            return True
        if answer and step is not None:
            self._finish_step(self._items[self._current_idx or 0][0], step)
        self._copied = False
        return True

    def _keep_copy(self, copied: tuple[object, ...]) -> bool:
        """Return whether the step that was copied is still there after the folder was read again.

        *copied* is that step's _work. If the step is still there, make its row current and
        leave it copied. Otherwise CLICK may hold a paste that ClickNick cannot place
        (_note_unplaced).
        """
        name = copied[0]
        for idx, (item, *_) in enumerate(self._items):
            if item != name:
                continue
            self._current_idx = idx
            if item not in self._done and self._work() == copied:
                self._copied = True
                self._view_name = item
                step = self._current_step()
                self._view_block = step.block if step is not None else 0
                return True
            self._current_idx = None
            self._note_unplaced(item)
        return False

    def _save_holds(self, work: tuple[object, ...] | None) -> bool:
        """Return whether CLICK's last save clearly holds *work*, the _work of an earlier step.

        It does if the rungs that the step pastes match the save. A step that deletes never
        counts, because an edited rung looks like a deleted one. A whole program never counts,
        because a save that holds it leaves the row nothing to do.
        """
        if work is None or not isinstance(step := work[1], PasteStep):
            return False
        change = self._changes.get(str(work[0]))
        if change is None or change.unreadable:
            return False
        return bool(step.rungs) and not change.touches(step.rungs)

    def _say_why_kept(self, wanted: str) -> None:
        """Say why the copied step stays current although a rung apply asked for *wanted*."""
        name = self._items[self._current_idx or 0][0]
        line = f'{_KEPT_STEP} Finish the step and click "Next"'
        if wanted.casefold() != name.casefold():
            line += f". Then click the row of {wanted}"
        self._say(f"{line}\n{self._message}".rstrip("\n"))

    def _drop_kept_line(self) -> None:
        """Remove the line that _say_why_kept added to the card's message."""
        first, _, rest = self._message.partition("\n")
        if first.startswith(_KEPT_STEP):
            self._say(rest)

    def _note_unplaced(self, name: str) -> None:
        """Copy the program whole until CLICK saves, because CLICK may hold pastes of it.

        A program that CLICK lacks is always copied whole, so it needs no note.
        """
        if name in self._programs and name not in self._missing_in_click:
            self._unplaced.add(name)
            self._done.discard(name)

    def _whole_placement(self, name: str) -> str:
        """Say how a whole program goes into CLICK, given what CLICK has of it."""
        clear_first = (
            f"In CLICK, {_select(1, None)}. Press {key('Delete')}. Then press {key('Ctrl+V')}"
        )
        if name in self._unplaced:
            return clear_first  # CLICK holds what was pasted of it before
        change = self._changes.get(name)
        if change is None:
            return (
                f"In CLICK, click the rung number {rung(1)}. If the program has rungs, press "
                f"{_SHIFT_DOWN} until the last rung is selected too, and press {key('Delete')}. "
                f"Then press {key('Ctrl+V')}"
            )
        # A copy ClickNick cannot read may hold rungs even when none could be counted
        if not (change.before or change.unreadable) or name in self._missing_in_click:
            # In a program with no rungs, a click lower down the ladder can select an empty
            # rung below rung 1. CLICK then keeps the empty rungs above the paste.
            return f"In CLICK, {_PASTE_INTO_NO_RUNGS}"
        return clear_first

    def _detail(self, name: str, rungs: int) -> str:
        """Return the grey line of a file's card, such as "15 rungs · 4 changed"."""
        count = "" if name in (_NICKNAMES_NAME, _TAGS_NAME) else _count_rungs(rungs)
        return " · ".join(part for part in (count, self._click_label(name)) if part)

    def _click_label(self, name: str) -> str:
        """Return a short text that says how the file compares with CLICK, such as "New"."""
        if name == _NICKNAMES_NAME:
            return self._nicknames_label()
        if name == _TAGS_NAME:
            return self._tags_label()
        if self._left_out(name):
            return "unreadable"
        if name in self._only_in_click:
            return f"{_CLICK_ONLY}, kept" if self._kept(name) else _CLICK_ONLY
        change = self._changes.get(name)
        if change is None:
            return ""
        if name in self._unplaced:
            return _CLICK_UNSAVED
        if not change.differs:
            return _CLICK_MATCHES
        label = _CLICK_NEW if name in self._missing_in_click else _change_label(change)
        skipped = self._skipped_in(name)
        if self._all_skipped(name):
            return f"{label}, all skipped"
        return f"{label}, {skipped} skipped" if skipped else label

    def _update_progress_text(self) -> None:
        todo = [
            name
            for name, *_ in self._items
            if name != _TAGS_NAME
            and not self._matches_click(name)
            and not self._all_skipped(name)
            and not self._left_out(name)
        ]
        done_n = sum(1 for name in todo if name in self._done)
        text = f"{done_n} of {len(todo)} done"
        matching = sum(
            1 for name, *_ in self._items if name != _TAGS_NAME and self._matches_click(name)
        )
        if matching:
            text += f" · {matching} up to date in CLICK"
        skipped = self._skipped_count()
        if skipped:
            text += f" · {skipped} difference{'s' if skipped != 1 else ''} skipped"
        if self._only_in_click:
            text += f" · {len(self._only_in_click)} only in CLICK"
        if left_out := self._left_out_names():
            text += f" · {len(left_out)} unreadable"
        self._progress_lbl.configure(text=text)

    # ------------------------------------------------------------------
    # Rung diff pane
    # ------------------------------------------------------------------

    def _click_sources(self) -> BundleSources:
        """Return the program in CLICK as pyrung source. Generate it the first time it is shown."""
        csv_dir = self._saved_program.csv_dir
        if csv_dir is None:
            return self._before_sources or BundleSources()
        if self._before_sources is None:
            self._before_sources = BundleSources.round_trip(csv_dir)
        return self._before_sources

    def _nicknames(self) -> dict[str, str]:
        """Return the nickname of each address in CLICK's database.

        The first pane draws these nicknames above the addresses. A rung of that pane without
        source also shows them in its text. They come from the store's base layer, which
        holds what CLICK's database holds after every Sync. So they match CLICK's ladder
        before CLICK saves. With no store, they come from the nicknames.csv of CLICK's last
        save.
        """
        store = self._nicknames_store()
        if self._click_nicknames is None:
            csv_dir = self._saved_program.csv_dir
            if store is not None:
                self._click_nicknames = _named_addresses(store.base_state)
            elif csv_dir is not None:
                self._click_nicknames = click_nicknames(csv_dir)
        return self._click_nicknames or {}

    def _after_nicknames(self) -> dict[str, str]:
        """Return the nickname of each address once the paste is done.

        The second pane draws these. For the workspace, they are the store's visible rows,
        which hold the Tags that are not synced yet. For a folder, its nicknames.csv sets the
        addresses it lists, and an empty nickname there clears one. CLICK's database names the
        other addresses (_nicknames). If the nicknames are skipped, or the file has no
        nickname column, CLICK keeps its own.
        """
        store = self._nicknames_store()
        if store is not None and self._has_tags_row():
            if self._tags_nicknames is None:
                self._tags_nicknames = _named_addresses(store.visible_state)
            return self._tags_nicknames
        names = dict(self._nicknames())
        rows = self._nickname_rows
        if rows is None or self._nicknames_skipped or "nickname" not in self._nickname_fields:
            return names
        for row in rows.values():
            # CLICK stores a nickname without spaces or tabs at either end
            nickname = row.nickname.strip(" \t")
            if nickname:
                names[row.display_address] = nickname
            else:
                names.pop(row.display_address, None)
        return names

    def _proposed_sources(self) -> BundleSources:
        """Return the folder's programs as pyrung source.

        Use the workspace's own source if there is one. Otherwise generate it.
        """
        if self._after_sources is None:
            sources = BundleSources.round_trip(self._folder)
            # The copy uses the rungs as read, so the panes must not show later ones
            if _csv_files(self._folder) != self._read_files:
                left = list_csv_folder(self._folder)
                sources = BundleSources(error=_FILES_CHANGED if left else _FILES_GONE)
            self._after_sources = sources
        return self._after_sources

    def _nicknames_store(self) -> AddressStore | None:
        """Return the store that the panes take their nicknames from, or None.

        Observe a store that the window has not seen, and stop observing the one before.
        """
        store = self._get_project_store()
        if store is not self._names_store:
            if self._names_store is not None:
                self._names_store.remove_observer(self._on_names_changed)
            if store is not None:
                store.add_observer(self._on_names_changed)
            self._names_store = store
            self._on_names_changed()
        return store

    def _on_names_changed(self, _sender: object = None, _affected: set[int] | None = None) -> None:
        """Read the nicknames again after a Sync, an edit or a discard, and redraw the panes.

        The redraw waits for the timer, so a run of changes draws the panes once.
        """
        self._click_nicknames = self._tags_nicknames = None
        self._names_timer.start()

    def _redraw_nicknames(self) -> None:
        """Draw the panes again if their nicknames changed.

        The scroll, the bars that the user pressed and the step stay as they are.
        """
        if not self.winfo_exists() or self._view_name in (None, _TAGS_NAME):
            return
        content = self._describe_view()
        if content != self._panes.content:
            self._panes.show(content, keep_scroll=True)

    def _describe_view(self) -> PanesContent:
        """Return what the panes show for the viewed row."""
        name = self._view_name
        if name is None:
            return PanesContent()
        if name == _TAGS_NAME:
            return PanesContent()  # The Address Editor's sheet shows in place of the panes
        if name == _NICKNAMES_NAME:
            # The headings carry the Keep buttons, so they show with no rungs under them
            return PanesContent(
                "CLICK's own nicknames",
                "The folder's nicknames, to stage for you to Sync",
                note=self._describe_nicknames(),
            )

        change = self._only_in_click.get(name)
        if change is None:
            program = self._programs.get(name)
            if program is not None and program.error:
                return PanesContent(
                    note=f"{name} could not be read: {program.error}\n"
                    "It is left out. CLICK keeps what it has of it."
                )
            change = self._changes.get(name)
            if change is None:
                if self._saved_program.csv_dir is None:
                    return PanesContent(note=self._saved_program.note)
                if not self._click_compared:
                    return PanesContent(
                        note="This folder has no main.csv, so it is not compared with CLICK's "
                        "program."
                    )
                return PanesContent(note=f"{name} could not be compared with CLICK's program.")
            if not change.differs:
                apart = ", apart from comment spacing" if change.spacing_only else ""
                return PanesContent(note=f"{name} matches CLICK's last save{apart}.")

        before, after = self._click_sources(), self._proposed_sources()
        note = ""
        if after.error in (_FILES_CHANGED, _FILES_GONE):
            note = "" if name in self._only_in_click else after.error
        elif after.error and not after.text(name) and name not in self._only_in_click:
            # For example, pyrung may refuse a nicknames.csv. The error names the line.
            note = (
                f"pyrung could not convert the rungs from {self._source.label}, so they are "
                f"listed by their instructions. The error was: {after.error}"
            )
        elif not before.text(name) and not after.text(name):
            note = (
                "pyrung could not show this program as text. "
                "Each rung is listed by its instructions."
            )
        if name in self._only_in_click or name in self._done or self._stepped_change(name) is None:
            return self._program_content(name, change, note)
        return self._difference_content(name, change, note)

    def _extra_rungs(self, name: str, change: ProgramChange, block: int | None) -> Extra:
        """Return how many more unchanged rungs the user asked to see beside the differences.

        *block* is the difference that the panes show. None if they show the whole program.
        Another difference, step, choice or comparison with CLICK starts with none.
        """
        shown = (
            name,
            block,
            self._saved_program.generation,
            self._current_idx,
            self._current_step(),
            self._skipped_of(name),
            self._pasted.get(name, frozenset()),
            name in self._done,
            name in self._only_in_click and self._kept(name),
        )
        if change is not self._extra_change or shown != self._extra_shown:
            self._extra, self._extra_change, self._extra_shown = {}, change, shown
            self._panes.forget_presses()
        return self._extra

    def _on_more(self, more: MoreRungs) -> None:
        """Show more unchanged rungs, after a click on a bar such as "▲ 5 more"."""
        before = self._extra
        self._extra = {**before, more.place: before.get(more.place, 0) + more.count}
        content = self._describe_view()
        self._panes.show_more(content, more)

    def _fill_panes(self) -> None:
        """Show more unchanged rungs at the bars, while they fit in the empty room of the panes.

        The panes call this when they have empty room under their rows. The bars take turns,
        the bar below first, one rung at a time. A rung is added only if every row then still
        fits, so the panes never start to scroll.
        """
        content = self._describe_view()
        if content != self._panes.content:
            return  # The view changed since the panes were drawn. The next drawing asks again.
        room = self._panes.seen()
        extra = dict(self._extra)
        added = False
        last = None
        for _ in range(_FILL_MOST):
            # The bar that just got a rung goes last, so the bars take turns
            bars = sorted(
                self._panes_bars(content),
                key=lambda more: (more.place == last, more.place[1] == "above"),
            )
            for more in bars:
                self._extra = {**extra, more.place: extra.get(more.place, 0) + 1}
                trial = self._describe_view()
                if self._panes.rows_height(trial) <= room:
                    extra, content, added, last = dict(self._extra), trial, True, more.place
                    break
            else:
                break
        self._extra = extra
        if added:
            self._panes.show(content, keep_scroll=True)

    @staticmethod
    def _panes_bars(content: PanesContent) -> list[MoreRungs]:
        """Return the bars in the rows of *content*, from the top."""
        return [shown.more for shown in content.panes.now if shown.more is not None]

    def _difference_content(self, name: str, change: ProgramChange, note: str) -> PanesContent:
        """Return the panes of the viewed difference, of a program that is stepped through."""
        block = min(self._view_block, len(change.differences) - 1)
        skipped = self._skipped_of(name)
        panes = difference_panes(
            change,
            name,
            block,
            before=self._click_sources(),
            after=self._proposed_sources(),
            skipped=skipped,
            nicknames=self._nicknames(),
            after_nicknames=self._after_nicknames(),
            extra=self._extra_rungs(name, change, block),
            ignore_spacing=self._ignore_spacing_var.get() and not change.unreadable,
        )
        goes = sum(rung.state == "goes" for rung in panes.now)
        adds = sum(rung.block is not None for rung in panes.after)
        check = ""
        red = "rung" if goes == 1 else f"{goes} rungs"
        step = self._current_step()
        here = (
            self._current_idx is not None
            and self._items[self._current_idx][0] == name
            and step is not None
            and step.block == block
        )
        if change.differences[block] in skipped:
            now = "CLICK keeps this, because you skipped the difference" if panes.now else ""
            then = "Skipped: these rungs are not pasted"
        elif self._pasted_already(name, block):
            # CLICK has no numbers any more for the rungs that the paste replaced
            panes = _left_side(panes, lambda rung: replace(rung, number=None))
            now, then = "In CLICK before the paste", "In CLICK after the steps of this program"
        else:
            where = "In CLICK now" if here else "In CLICK when you reach this step"
            instead = "it" if goes == 1 else "them"
            if not goes:
                now, then = (
                    f"{where}: the new rungs go in here",
                    f"After the paste: {_new_rungs(adds)}",
                )
            elif adds:
                shaded = f"the red {red}" if goes == 1 else f"the {goes} red rungs"
                now = f"{where}: select {shaded}"
                then = f"After the paste: {_new_rungs(adds)} in place of {instead}"
            else:
                shaded = f"the red {red}" if goes == 1 else f"the {goes} red rungs"
                asks = here and self._asks_before_delete(name, step)
                verb = "the step deletes" if asks else "delete"
                now = f"{where}: {verb} {shaded}"
                then = f"After the delete: nothing in place of {instead}"
            if here:
                check = "paste" if adds else "delete"
        return PanesContent(
            now,
            then if panes.after or check == "delete" else "",
            panes,
            note,
            check,
            trim=True,
            about=(name, block),
            now_nicknames=self._nicknames(),
            after_nicknames=self._after_nicknames(),
            rungs=step_rungs(change, block),
            last_number=_last_number(change),
        )

    def _program_content(self, name: str, change: ProgramChange, note: str) -> PanesContent:
        """Return the panes of every difference of a program that is pasted or deleted whole."""
        done = name in self._done
        kept = name in self._only_in_click and self._kept(name)
        # A done row's panes show what CLICK's last save had
        pasted = frozenset() if done else self._pasted.get(name, frozenset())
        numbered = done or name not in self._unplaced
        panes = program_panes(
            change,
            name,
            before=self._click_sources(),
            after=self._proposed_sources(),
            skipped=self._skipped_of(name),
            pasted=pasted,
            numbered=numbered,
            nicknames=self._nicknames(),
            after_nicknames=self._after_nicknames(),
            extra=self._extra_rungs(name, change, None),
            ignore_spacing=self._ignore_spacing_var.get() and not change.unreadable,
        )
        saved = done or not numbered
        now = "In CLICK's last save" if saved else "In CLICK now"
        check = ""
        if name in self._only_in_click:
            if kept:
                panes = _left_side(panes, lambda rung: replace(rung, state="same"), after=False)
                now = "CLICK keeps these rungs"
            else:
                now += ": these rungs go away with the program"
            # The heading carries a Keep button, so it shows over the empty pane
            then = "After the delete: CLICK no longer has the program"
        else:
            then = f"After the paste: what changes in {name}"
        missing = name in self._missing_in_click
        if missing:
            # CLICK does not have the program. The heading carries a Keep button, so it shows
            # over the empty pane and says what that Keep keeps.
            now = "Not in CLICK"
        if not done and not kept:
            check = "delete" if name in self._only_in_click else "paste"
        return PanesContent(
            now if panes.now or missing else "",
            then if panes.after or name in self._only_in_click else "",
            panes,
            note,
            check,
            block=self._view_block,
            about=name,
            now_nicknames=self._nicknames(),
            after_nicknames=self._after_nicknames(),
            rungs=(change.before, change.after),
            last_number=_last_number(change),
        )

    def _copy_state(self, name: str | None, block: int | None) -> str | None:
        """Return whether difference *block* of program *name* can be copied.

        Return "differs" for a difference that CLICK does not have yet, and "skipped" for
        one that the user skipped. Return None for a difference already pasted, for any
        difference of a done program, and for a program only in CLICK that CLICK keeps.
        """
        if name is None or block is None or name in self._done:
            return None
        if name in self._only_in_click:
            if self._kept(name):
                return None
            change = self._only_in_click[name]
        else:
            change = self._changes.get(name)
        if change is None or not 0 <= block < len(change.differences):
            return None
        key = change.differences[block]
        if key in self._pasted.get(name, ()):
            return None
        return "skipped" if key in self._skipped_of(name) else "differs"

    def _copy_target(self, block: int | None = None) -> tuple[str, int] | None:
        """Return the program and the difference that Copy copies, or None if none can be copied.

        *block* is a difference of the panes' program. None means the difference that the panes
        are on.
        """
        content = self._panes.content
        name, shown = content.about if isinstance(content.about, tuple) else (content.about, None)
        if block is None:
            block = shown if shown is not None else content.block
        if not isinstance(name, str) or self._copy_state(name, block) is None:
            return None
        assert block is not None
        return name, block

    def _can_copy_difference(self, block: int) -> bool:
        return self._copy_target(block) is not None

    def _copy_difference(self, block: int | None = None) -> None:
        """Copy a difference, as markdown with its pyrung code.

        *block* is a difference of the panes' program. None copies the difference that the
        panes are on. While the panes show a program that is copied whole, None copies every
        difference of it that CLICK does not have yet, under one heading, because the paste
        brings in all of them. The text shows the rungs that a difference changes, also when
        the user skipped it.
        """
        content = self._panes.content
        if block is None and isinstance(content.about, str):
            name = content.about
            change = self._only_in_click.get(name) or self._changes.get(name)
            blocks = [
                b
                for b in range(len(change.differences) if change else 0)
                if self._copy_state(name, b) == "differs"
            ]
            if blocks:
                texts = [
                    self._difference_text(name, b, heading=i == 0) for i, b in enumerate(blocks)
                ]
                self._put_on_clipboard("\n".join(text for text in texts if text))
                return
        target = self._copy_target(block)
        if target is None:
            return
        text = self._difference_text(*target)
        if text:
            self._put_on_clipboard(text)

    def _difference_text(self, name: str, block: int, *, heading: bool = True) -> str:
        """Return difference *block* of program *name* as markdown (``difference_markdown``)."""
        change = self._only_in_click.get(name) or self._changes[name]
        key = change.differences[block]
        panes = difference_panes(
            change,
            name,
            block,
            before=self._click_sources(),
            after=self._proposed_sources(),
            # Drawn as not skipped, so that the text shows what the difference changes
            skipped=self._skipped_of(name) - {key},
            nicknames=self._nicknames(),
            after_nicknames=self._after_nicknames(),
            ignore_spacing=self._ignore_spacing_var.get() and not change.unreadable,
        )
        return difference_markdown(
            name,
            panes,
            block,
            left_out=self._copy_state(name, block) == "skipped",
            heading=heading,
        )

    def _put_on_clipboard(self, text: str) -> None:
        """Put *text* on the clipboard."""
        self.clipboard_clear()
        self.clipboard_append(text)

    def _update_difference_bar(self) -> None:
        """Say which difference is being looked at, and whether it is taken."""
        self._update_difference_texts()
        # Only a grey label with text takes a share of the toolbar's spare width
        info = self._card_view.info_row
        for column, label in enumerate((self._detail_lbl, self._review_lbl)):
            info.columnconfigure(column, weight=1 if label.whole else 0)

    def _update_difference_texts(self) -> None:
        """Set the texts of the difference bar, of its grey labels and of the Keep buttons."""
        differences = self._all_differences()
        here = self._viewed_difference(differences)
        unreviewed = sum(
            1
            for name, *_ in self._folder_items
            if self._choosable(name) and name not in self._viewed
        )
        self._review_lbl.configure(
            text=f"{unreviewed} program{'s' if unreviewed != 1 else ''} not reviewed yet"
            if unreviewed
            else ""
        )
        moving = "normal" if differences else "disabled"
        self._prev_btn.configure(state=moving)
        self._next_btn.configure(state=moving)
        # Copy works only on a difference that still differs from CLICK
        self._copy_btn.configure(state="disabled")
        if self._view_name == _TAGS_NAME:
            self._bar_lbl.configure(text=_TAGS_NAME)
            self._panes.show_keep(None)
            self._detail_lbl.configure(text="")
            return
        if self._view_name == _NICKNAMES_NAME:
            # The nicknames are taken or skipped as a whole. Skipping stays available when
            # CLICK's database or a readable file is missing, so the user can go on.
            choosable = not self._nicknames_in_click()
            self._bar_lbl.configure(text=_NICKNAMES_NAME)
            self._panes.show_keep(not self._nicknames_skipped, enabled=choosable)
            self._detail_lbl.configure(
                text="Skipped: CLICK keeps its nicknames" if self._nicknames_skipped else ""
            )
            return
        if self._view_name in self._only_in_click:
            # A program only in CLICK is deleted or kept as a whole
            kept = self._kept(self._view_name)
            self._bar_lbl.configure(text=_CLICK_ONLY)
            self._panes.show_keep(not kept, enabled=self._view_name not in self._done)
            self._detail_lbl.configure(text="Kept: CLICK keeps the program" if kept else "")
            # As on the right-click menu, the delete can be copied until it is done. The panes
            # still show the program before this one, so the check goes by the program's name.
            if self._copy_state(self._view_name, self._view_block) is not None:
                self._copy_btn.configure(state="normal")
            return
        change = self._choosable(self._view_name)
        if change is None or self._view_name is None or here is None:
            count = len(differences)
            self._bar_lbl.configure(
                text=f"{count} difference{'s' if count != 1 else ''}" if count else "No differences"
            )
            self._panes.show_keep(None)
            self._detail_lbl.configure(text="")
            return
        self._bar_lbl.configure(text=f"Difference {here + 1} of {len(differences)}")
        if self._copy_state(self._view_name, self._view_block) is not None:
            self._copy_btn.configure(state="normal")
        key = change.differences[self._view_block]
        skipped = key in self._skipped_of(self._view_name)
        locked = self._locked(self._view_name, self._view_block)
        self._panes.show_keep(not skipped, enabled=not locked)
        if skipped:
            above = rungs_above(change, self._view_block, self._skipped_of(self._view_name))
            detail = _what_skipping_keeps(change, self._view_block, above)
        elif self._view_name not in self._done and self._pasted_already(
            self._view_name, self._view_block
        ):
            detail = "Pasted"
        else:
            detail = ""
        self._detail_lbl.configure(text=detail)

    def _show_diff(self, *, keep_scroll: bool = False) -> None:
        """Show how the viewed row's program differs from CLICK.

        Scroll to the difference being looked at. If *keep_scroll* is set, stay where the
        panes were.
        """
        content = self._describe_view()
        name = self._view_name
        if name is not None and (content.panes.now or content.panes.after):
            if self._choosable(name) is not None:
                self._viewed.add(name)
        self._update_difference_bar()
        self._update_card()
        self._panes.show(content, keep_scroll=keep_scroll)
        self._show_tags_sheet(name == _TAGS_NAME)

    # ------------------------------------------------------------------
    # Row highlighting
    # ------------------------------------------------------------------

    def _pending_icon(self, name: str) -> str:
        """Return the icon for a program still to paste.

        The icon is a filled dot until the program's difference has been shown, and a
        hollow one after that. A program with no differences to take or skip always gets
        the hollow one.
        """
        if self._choosable(name) is not None and name not in self._viewed:
            return _ICON_UNREVIEWED
        return _ICON_PENDING

    def _file_card(self, idx: int) -> FileCard:
        """Return what the list shows for the file of row *idx*: its mark, lines and colours."""
        name, _path, rungs, description = self._items[idx]
        mark, background, foreground = self._pending_icon(name), None, None
        if name in self._done:
            mark, background = _ICON_DONE, _BG_DONE
        elif idx == self._current_idx:
            mark, background = _ICON_CURRENT, _BG_CURRENT
        elif self._left_out(name):
            mark, background, foreground = _ICON_SKIPPED, _BG_LEGACY, _FG_LEGACY
        elif self._matches_click(name):
            mark, foreground = _ICON_MATCHES, _FG_MATCHES
        elif self._all_skipped(name):
            mark, foreground = _ICON_SKIPPED, _FG_MATCHES
        elif name in self._only_in_click:
            mark, foreground = _ICON_ONLY_IN_CLICK, _FG_ONLY_IN_CLICK
        elif self._has_legacy(name):
            background, foreground = _BG_LEGACY, _FG_LEGACY
        return FileCard(
            mark,
            name,
            self._detail(name, rungs),
            description,
            background,
            foreground,
            up_to_date=self._up_to_date(name),
        )

    def _up_to_date(self, name: str) -> bool:
        """Return whether the file's card goes in the list's Up to date group.

        The file's card says "Up to date", or the Tags row says "Synced". A Tags row that says
        "needs CLICK's database" stays out of the group.
        """
        if name == _TAGS_NAME:
            return self._tags_unsynced == 0
        return self._matches_click(name)

    def _update_highlights(self) -> None:
        self._files.show([self._file_card(idx) for idx in range(len(self._items))])
        self._update_progress_text()

    # ------------------------------------------------------------------
    # Action button state
    # ------------------------------------------------------------------

    @staticmethod
    def _nothing_to_copy(step: PasteStep | None) -> bool:
        """Return whether the step only deletes rungs, so the user does it in CLICK alone."""
        return step is not None and not step.rungs

    def _empty_whole(self, name: str, step: PasteStep | None) -> bool:
        """Return whether the program is copied whole and has no rungs, so CLICK's are deleted."""
        program = self._programs.get(name)
        if step is not None or program is None or program.rungs is None:
            return False
        return name not in self._only_in_click and not self._whole_program(name, program.rungs)

    def _ask(self, show: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Open the message box *show* and return its answer.

        While the box is open, the Ctrl+C check does nothing (_check_step), and the strip on
        CLICK's ladder grid hides. If the user copied CLICK's rungs then, the card says so once
        the caller is done with the answer.
        """
        self._questions += 1
        self._click_strip.pause()
        try:
            return show(*args, **kwargs)
        finally:
            self._questions -= 1
            if not self._questions:
                self._click_strip.resume()
            if not self._questions and self._copy_dropped:
                self._copy_dropped = False
                self.after_idle(self._say_copy_dropped)

    def _say_copy_dropped(self) -> None:
        """Say that a copy in CLICK came while a box was open, if the card still waits on one."""
        if not self.winfo_exists() or self._check_step() is None:
            return
        self._say(
            "ClickNick did not check the rungs that you copied while a question was open. "
            f"Press {key('Ctrl+C')} in CLICK again."
        )

    def _say(self, message: str) -> None:
        """Show *message* on the card until the step changes."""
        self._message = message
        self._update_card()

    def _show_step(self) -> None:
        """Show the current step on the card, without an earlier message."""
        self._say("")

    def _update_card(self) -> None:
        """Bring the card up to date with the current step and what is being looked at.

        Watch for a copy in CLICK only while the card asks for one (_check_step). Load the
        rungs of a step that pastes once it opens (_load_on_open).
        """
        if self._load_unused() and self._opened_at != self._place():
            # The step changed under rungs that ClickNick loaded and that CLICK has not seen
            self._copied = False
        self._held_shown = self._holds_step_copy()
        card = self._card()
        self._card_view.show(card)
        self._click_strip.show(card)
        self._card_wanted = self._card_open(card)
        if self._check_step() is None:
            self._copy_watch.stop()
        else:
            self._copy_watch.start()
        self._follow_step()
        self._fit_later()

    def _loads_on_open(self) -> PasteStep | None:
        """Return the current step if ClickNick loads its rungs as it opens, or None.

        That is a step of a difference that pastes rungs, as long as nothing is loaded and no
        box is open. A step whose Load rungs asks about a comment that ClickNick could not read
        loads nothing until the user clicks the button.
        """
        idx = self._current_idx
        if idx is None or self._copied or self._questions or self._is_nickname_step(idx):
            return None
        name = self._items[idx][0]
        step = self._current_step()
        if (
            step is None
            or not step.rungs
            or name not in self._changes
            or self._rest_skipped(name)
            or any(self._unread_comments(name, step))
        ):
            return None
        return step

    def _follow_step(self) -> None:
        """Load the rungs of a step that just opened, and watch the clipboard and CLICK.

        The load waits until the window is idle, so that the step's card shows first.
        """
        place = self._place()
        if self._loads_on_open() is not None and self._opened_at != place:
            self._opened_at = place
            self.after_idle(lambda: self._load_on_open(place))
        if self._copied and self._copy_seq is not None:
            if not self._step_timer:
                self._step_timer = self.after(_STEP_WATCH_MS, self._watch_step)
        elif self._step_timer:
            self.after_cancel(self._step_timer)
            self._step_timer = ""

    def _load_on_open(self, place: tuple[object, ...] | None) -> None:
        """Load the rungs of the step at *place*, if it is still the current step.

        Nothing is said if the load fails, or if no CLICK is connected. The card then offers
        Load rungs, and a click on it says why.
        """
        if not self.winfo_exists() or not self._still_at(place) or self._current_idx is None:
            return
        step = self._loads_on_open()
        if step is not None:
            self._copy_rungs(self._current_idx, step, opening=True)

    def _holds_step_copy(self) -> bool:
        """Return whether the clipboard still holds the rungs that the current step loaded.

        A copy in CLICK that the Ctrl+C check read replaced them (_replaced_at).
        """
        if not self._copied or self._copy_seq is None:
            return False
        if self._replaced_at is not None and self._replaced_at == self._place():
            return False
        return clipboard_sequence() == self._copy_seq

    def _click_in_front(self) -> bool:
        """Return whether the connected CLICK, or one of its boxes, is the foreground window.

        Neither call sends CLICK a message.
        """
        hwnd = self._get_click_hwnd()
        pid = WIN32.get_pid(hwnd) if hwnd else ""
        return bool(pid) and WIN32.get_foreground_pid() == pid

    def _watch_step(self) -> None:
        """Bring the card up to date when the clipboard changes, and note when CLICK is in front.

        Rungs that ClickNick loaded as the step opened count as maybe pasted once CLICK is
        the foreground window while they are on the clipboard (_maybe_pasted).
        """
        self._step_timer = ""
        if not self.winfo_exists():
            return
        # Set the next tick first, so that an error below does not stop the watch
        self._step_timer = self.after(_STEP_WATCH_MS, self._watch_step)
        held = self._holds_step_copy()
        if held and self._load_unused() and self._click_in_front():
            self._seen_in_click = True
        if held != self._held_shown:
            self._update_card()

    def _card(self) -> StepCard:
        """Return the card to show, with the state of the Ctrl+C check for the heading line.

        If the panes show something other than the current step, the card only says what that
        is. The buttons of the step then never stand beside the rungs of another one.
        """
        name = self._view_name
        idx = self._current_idx
        if name is None or idx is None:
            return self._toolbar_card(self._step_card())
        step = self._current_step()
        if name == self._items[idx][0] and (step is None or step.block == self._view_block):
            return self._toolbar_card(self._step_card())
        return self._toolbar_card(self._look_card(name), looking=True)

    def _toolbar_card(self, card: StepCard, *, looking: bool = False) -> StepCard:
        """Add what the heading line and the toolbar show to *card*.

        That is the check's mark, the status and the step's kind. A check's result shows its
        short words in the title's place. Any other message shows its first sentence there.
        """
        check: CheckMark = ""
        status = first_sentence(card.message) if card.message else ""
        checks = not looking and self._check_step() is not None
        if checks:
            check = "wait"
            checked = self._checked
            if checked is not None and checked[0] == self._place():
                _place, mark, short, message = checked
                if card.message.startswith(message):
                    check, status = mark, short
        # The strip on CLICK's ladder grid shows the current step, not a look at another one
        click = None if looking else card.click
        idx = self._current_idx
        if looking or idx is None:
            return replace(card, check=check, status=status, click=click)
        name = self._items[idx][0]
        step = self._current_step()
        return replace(
            card,
            check=check,
            status=status,
            click=click,
            kind=self._step_kind(name, step),
            decision=self._asks_to_decide(name, step),
        )

    def _step_kind(self, name: str, step: PasteStep | None) -> str:
        """Return the kind of the current step, such as "replace" or "delete"."""
        if self._is_nickname_step(self._current_idx):
            return "nicknames"
        if name == _TAGS_NAME:
            return "tags"
        if name in self._only_in_click:
            return "delete_program"
        if step is None:
            return "whole"
        if not step.rungs:
            return "delete"
        return "replace" if step.over else "add"

    def _asks_to_decide(self, name: str, step: PasteStep | None) -> bool:
        """Return whether a note of the current step asks the user to decide something.

        That is a lost End or Return, or a Load rungs or a Delete that asks first about a comment
        that ClickNick could not read.
        """
        if self._is_nickname_step(self._current_idx):
            return False
        if name in self._only_in_click:
            return self._asks_before_delete(name, None)
        if name not in self._changes:
            return False
        return (
            bool(self._end_notes(name, step))
            or any(self._unread_comments(name, step))
            or self._asks_before_delete(name, step)
        )

    def _card_open(self, card: StepCard) -> bool:
        """Return whether the full card shows under the toolbar for *card*.

        The "N notes" button opens it at this step only. A note that asks for a decision
        opens it, unless the user closed it at this step. Then the user's own choice holds,
        if they made one. Until they do, it shows at every step. The result of a check never
        opens or closes it.
        """
        if self._card_opened_at == self._place():
            return True
        if card.decision and self._card_closed_at != self._place():
            return True
        if self._card_choice is not None:
            return self._card_choice
        return bool(card.kind)

    def _on_toggle_card(self) -> None:
        """Open or close the full card, and remember the choice for the next steps."""
        is_open = not self._card_view.is_open
        self._card_choice = self._card_wanted = is_open
        self._card_opened_at = None
        self._card_closed_at = None if is_open else self._place()
        # The user asked for the card, so a low window does not close it at this step
        self._card_squeeze_off_at = self._place() if is_open else None
        _save_preferences(full_card=is_open)
        self._card_view.set_open(is_open)
        self._card_kept = None
        self._fit_later()

    def _on_open_notes(self) -> None:
        """Open the full card at this step only, as the "N notes" button asks.

        The saved choice stays as it was, so the next step shows the card as before.
        """
        place = self._place()
        self._card_opened_at = place
        self._card_closed_at = None
        # The user asked for the card, so a low window does not close it at this step
        self._card_squeeze_off_at = place
        self._card_wanted = True
        self._card_view.set_open(True)
        self._card_kept = None
        self._fit_later()

    def _look_card(self, name: str) -> StepCard:
        """Return the card for a row or difference that is not the current step."""
        where = ""
        change = self._choosable(name)
        block = self._view_block
        if name in self._done:
            title, text = f"Done: {name}", "This row is done."
        elif self._left_out(name):
            title, text = f"Left out: {name}", "ClickNick could not read this file."
        elif change is None or block >= len(change.differences):
            title, text = f"Only a look: {name}", "This row is not the current step."
        elif change.differences[block] in self._skipped_of(name):
            title = f"Skipped: difference {block + 1} of {name}"
            above = rungs_above(change, block, self._skipped_of(name))
            text = f"{_what_skipping_keeps(change, block, above).removeprefix('Skipped: ')}."
            text = text[0].upper() + text[1:] + f" To paste it, {_KEEP_RIGHT}."
        elif self._pasted_already(name, block):
            title = f"Pasted: difference {block + 1} of {name}"
            text = "You already pasted this difference."
        else:
            steps = self._program_steps(name)
            number, step = next(
                (
                    (number, step)
                    for number, step in enumerate(steps, start=1)
                    if step.block == block
                ),
                (0, None),
            )
            if step is None:
                title, text = f"Only a look: {name}", "This row is not the current step."
            else:
                title = f"Later: {_step_title(step)}"
                where = f"{name}, step {number} of {len(steps)}"
                text = "This is not the current step. Nothing to do here yet."
        go = CardLine(text, "Go to the current step", "go", current=True, numbered=False)
        return StepCard(title, where, self._message, self._look_notes(name), (go,))

    def _end_notes(self, name: str, step: PasteStep | None) -> tuple[str, ...]:
        """Return a warning for each End or Return that the step takes out of CLICK's program.

        A whole program can leave one out too, for example in a folder with edited CSVs.
        """
        change = self._changes.get(name)
        program = self._programs.get(name)
        if change is None or program is None or program.rungs is None:
            return ()
        numbered = True
        if step is not None:
            old = [
                (shown, change.before[saved - 1])
                for saved, shown in change.numbers_at(step).items()
            ]
            new = [
                program.rungs[number - 1] for number in step.rungs if number <= len(program.rungs)
            ]
        else:
            # Where the pastes cannot be placed, CLICK's last save is the best that is known
            numbered = name not in self._unplaced and not change.unreadable
            held = change.before
            if numbered:
                left = frozenset(change.differences) - self._pasted.get(name, frozenset())
                held = change.merged(left)
            old = list(enumerate(held, start=1))
            new = self._whole_program(name, program.rungs)
        notes = []
        for lost in lost_ends(old, new):
            word = lost.word
            rungs = f"CLICK's {_named_rungs(lost.numbers)}" if numbered else "CLICK's program"
            verb = "has" if len(lost.numbers) == 1 or not numbered else "have"
            kind = "with a condition" if lost.conditional else "without a condition"
            it = "it" if len(lost.numbers) == 1 else "them"
            deletes = step is not None and not step.rungs
            then = "delete" if deletes else "paste"
            if deletes:
                act = f"The delete removes {it}"
            elif lost.all_lost:
                act = f"The paste has none, so it removes {it}"
            else:
                act = "The paste has fewer, so CLICK loses at least one"
            notes.append(
                f"{rungs} {verb} {'an' if word == 'End' else 'a'} {word} instruction {kind}. "
                f"{act}. Check that you want to remove {it} before you {then}."
            )
        return tuple(notes)

    def _spacing_note(self, name: str, block: int | None) -> str:
        """Say on which rungs the paste changes the spacing of a comment.

        *block* is the difference that is pasted, or None for the whole program.
        """
        change = self._changes.get(name)
        if change is None:
            return ""
        skipped = self._skipped_of(name)
        left = skipped
        if block is not None:
            left = skipped - {change.differences[block]}
        rungs = respaced_comments(change, block, left)
        if not rungs:
            return ""
        comments = "comment" if len(rungs) == 1 else "comments"
        lead = "The paste" if left == skipped else "If you take this difference, the paste"
        return f"{lead} changes the spacing of the {comments} on {_named_rungs(rungs)}."

    def _program_legacy_note(self, name: str, change: ProgramChange) -> str:
        """Return the note about every old or unreadable encoding of the program."""
        instead = ""
        if name in self._only_in_click:
            instead = (
                "CLICK keeps it as it is."
                if self._kept(name)
                else "The step is to delete the program in CLICK."
            )
        note = _legacy_note(change, instead=instead)
        return f"{note}\n{_LAST_SAVE_NUMBERS}" if note else ""

    def _look_notes(self, name: str) -> tuple[str, ...]:
        """Return the notes on a row or difference that is not the current step."""
        change = self._only_in_click.get(name) or self._changes.get(name)
        if change is None or not change.differs:
            return ()
        notes = [self._program_legacy_note(name, change)]
        if name in self._changes and change.differences:
            stepped = self._stepped_change(name) is not None and name not in self._done
            block = min(self._view_block, len(change.differences) - 1) if stepped else None
            notes.append(self._spacing_note(name, block))
        return tuple(note for note in notes if note)

    def _next_line(self, text: str, *, enabled: bool = True, current: bool = False) -> CardLine:
        return CardLine(text, "Next →", "action", enabled, current)

    def _copy_lines(self, what: str, label: str, paste: str) -> tuple[CardLine, ...]:
        """Return the lines of a whole program's step that loads *what*: load, paste, go on."""
        copied = self._copied
        copy = (
            CardLine(
                f"{what} on the clipboard. To load again, click the program's row.",
                "Loaded",
                enabled=False,
                done=True,
            )
            if copied
            else CardLine(button=label, command="action", current=True)
        )
        return (
            copy,
            CardLine(f"{paste}.", current=copied),
            self._next_line("after the rungs appear in CLICK", enabled=copied),
        )

    def _load_line(self, name: str, step: PasteStep) -> CardLine:
        """Return the line of Load rungs on the card of a step that pastes.

        ClickNick loads the new rungs as the step opens (_load_on_open). The button stays, so
        the user can load them again. The line is current only while the clipboard does not
        hold them, so the button is the main button then.
        """
        count = len(step.rungs)
        label = load_label(count)
        new = _new_rungs(count)
        are = "is" if count == 1 else "are"
        held = self._holds_step_copy()
        if held:
            text = f"The {new} {are} on the clipboard."
        elif self._replaced_at is not None and self._replaced_at == self._place():
            text = (
                f"You copied rungs in CLICK, and they replaced the {new} on the clipboard. "
                f"To paste, click {label} first."
            )
        elif self._copied:
            text = f"The clipboard no longer holds the {new}. To paste, click {label} first."
        elif any(self._unread_comments(name, step)):
            text = f"{label} first, and answer its question."
        else:
            text = f"{label} onto the clipboard first."
        return CardLine(text, label, "load", current=not held, numbered=False)

    def _step_lines(self, name: str, step: PasteStep) -> tuple[CardLine, ...]:
        """Return the lines of a step that the user does in CLICK: select, act, and Next.

        The Ctrl+C check is a line of its own, for a user who wants it. A step that pastes
        also has the line of Load rungs. A delete step has nothing to load.
        """
        matched = self._matched_here()
        check = (CardLine(_check_line(step), numbered=False),) if _offers_check(step) else ()
        if step.delete:
            them = "it" if len(step.delete) == 1 else "them"
            return (
                CardLine(_select_line(step), current=not matched),
                *check,
                CardLine(_act_line(step), current=matched),
                self._next_line(f"after you delete {them}"),
            )
        held = self._holds_step_copy()
        select = (CardLine(_select_line(step)),) if _offers_check(step) else ()
        # Load rungs comes last. While the clipboard holds the new rungs, no line with a
        # button is current, so Next is the main button (_main_line).
        return (
            *select,
            *check,
            CardLine(_act_line(step), current=held),
            self._next_line("after the rungs appear in CLICK", enabled=self._copied),
            self._load_line(name, step),
        )

    def _new_subroutine_lines(self, idx: int) -> tuple[CardLine, ...]:
        """Return the line that creates the row's subroutine in CLICK, if it may be missing."""
        if not self._can_add_subroutine(idx):
            return ()
        return (
            CardLine(
                "Create the subroutine in CLICK. Skip this line if CLICK already has it.",
                "New Subroutine",
                "new_subroutine",
                enabled=not self._adding_subroutine,
            ),
        )

    def _only_in_click_card(self, name: str) -> StepCard:
        """Return what to do with a program that CLICK has and the folder lacks."""
        title = f"Delete subroutine {Path(name).stem} in CLICK"
        where = f"{name} is in CLICK but not in this folder"
        keep = f"To keep the program, {_KEEP_LEFT}."
        notes = []
        if legacy := _legacy_note(
            self._only_in_click[name],
            instead="CLICK keeps it as it is."
            if self._kept(name)
            else "The step is to delete the program in CLICK.",
        ):
            notes.append(legacy)
        if self._kept(name):
            go_on = f"to go on. To delete the program in CLICK, {_KEEP_RIGHT}."
            return StepCard(
                f"CLICK keeps {name}",
                where,
                self._message,
                tuple(notes),
                (self._next_line(go_on, current=True),),
            )
        notes.append(keep)
        waits = self._delete_waits_for_main(name)
        if waits or self._asks_before_delete(name, None):
            if waits:
                text = f"{self._main_first()}Then come back to delete subroutine {Path(name).stem}."
            else:
                text = f"{self._delete_line(name, None)}."
            lines = (
                CardLine(
                    text,
                    self._delete_label(name, None),
                    "action",
                    enabled=not waits,
                    current=True,
                ),
                self._next_line("after you delete it", enabled=False),
            )
        else:
            delete = delete_subroutine(f"subroutine {Path(name).stem}")
            lines = (
                CardLine(f"{self._subroutine_delete_lead()}{delete}.", current=True),
                self._next_line("after you delete it"),
            )
        return StepCard(title, where, self._message, tuple(notes), lines)

    def _main_first(self) -> str:
        """Return the sentence that says to do main's steps first, or an empty string.

        The rows of programs only in CLICK come after main's row, but the user can click
        one sooner. While main still has steps to do, each text that tells the user to
        delete such a program says to do those steps first. A change to CLICK's main program
        by hand would move the rungs that main's steps name.
        """
        main = next((other for other in self._programs if other.casefold() == "main.csv"), None)
        if main is None or not self._needs_paste(main):
            return ""
        return f"Do the steps of {main} first. "

    def _delete_waits_for_main(self, name: str) -> bool:
        """Return whether the question before the delete of *name* waits for main's steps.

        The user clicks OK only once main is done. A click on main's row forgets that OK,
        so an OK given before main's steps would be asked for again.
        """
        return (
            name in self._only_in_click
            and self._asks_before_delete(name, None)
            and bool(self._main_first())
        )

    def _subroutine_delete_lead(self) -> str:
        """Return the words before the steps that delete a program only in CLICK."""
        return f"{first}Then, in CLICK, " if (first := self._main_first()) else "In CLICK, "

    def _stepped_line(self, name: str) -> str:
        """Return why the program is stepped through under "Whole program", or an empty string."""
        if not self._copy_whole_var.get():
            return ""
        if kept := self._skipped_legacy(name):
            which = f"rung {kept[0]}" if len(kept) == 1 else f"rungs {_listed_rungs(kept)}"
            return (
                "ClickNick steps through this program and does not copy it whole. A whole "
                f"paste would replace CLICK's {which} with ClickNick's reading of the old "
                f"encoding. You skipped {which} to keep CLICK's own copy."
            )
        if self._has_unread_comments(name):
            return (
                "ClickNick steps through this program and does not copy it whole. ClickNick "
                "could not read some of its rung comments, and a whole paste would lose them. "
                "The steps leave the rungs that match alone."
            )
        return ""

    def _step_card(self) -> StepCard:
        """Return the card of the current step."""
        idx = self._current_idx
        if idx is None:
            return self._done_card()
        name, _path, rung_count, _ = self._items[idx]
        if self._is_nickname_step(idx):
            return self._nicknames_card()
        if name == _TAGS_NAME:
            return self._tags_card()
        if name in self._only_in_click:
            return self._only_in_click_card(name)
        if self._rest_skipped(name):
            which = "Every difference" if self._all_skipped(name) else "What is left"
            return StepCard(
                f"{which} of {name} is skipped",
                "CLICK keeps what it has",
                self._message,
                (),
                (
                    self._next_line(
                        f"to go on. To paste a difference, {_KEEP_RIGHT}.", current=True
                    ),
                ),
            )
        step = self._current_step()
        if step is not None:
            return self._difference_card(name, step)
        return self._whole_card(idx, name, rung_count)

    def _difference_card(self, name: str, step: PasteStep) -> StepCard:
        """Return the card of a step that pastes or deletes the rungs of one difference."""
        total = len(self._program_steps(name))
        # The steps done are the steps of the pasted differences
        number = total - len(self._current_steps()) + 1
        notes = [
            *self._end_notes(name, step),
            self._legacy_line(name, step),
            self._other_legacy_note(name, step),
            self._spacing_note(name, step.block),
            self._stepped_line(name),
        ]
        if self._asks_before_delete(name, step):
            them = "it" if len(step.delete) == 1 else "them"
            lines: tuple[CardLine, ...] = (
                CardLine(
                    f"{self._delete_line(name, step)}.",
                    self._delete_label(name, step),
                    "action",
                    current=True,
                ),
                self._next_line(f"after you delete {them}", enabled=False),
            )
        else:
            lines = self._step_lines(name, step)
        return StepCard(
            _step_title(step),
            f"{name}, step {number} of {total}",
            self._message,
            tuple(note for note in notes if note),
            lines,
            click=self._click_step(name, step, number, total),
        )

    def _click_step(self, name: str, step: PasteStep, number: int, total: int) -> ClickStep | None:
        """Return the step as the strip on CLICK's ladder grid shows it, or None.

        Every step of a difference has a strip. Its buttons follow the card. Load rungs shows
        at a step that pastes, and is the main button while the clipboard does not hold the
        new rungs. Next shows while the card's Next is enabled.
        """
        if self._rest_skipped(name):
            return None
        kind: StepKind
        insert_at, after = None, True
        if step.delete:
            kind = "delete"
            first, last = step.delete[0], step.delete[-1]
        elif step.over:
            kind = "replace"
            first, last = step.over[0], step.over[-1]
        else:
            kind = "add"
            first = last = _new_empty_rung(step)
            if _offers_check(step):
                insert_at, after = (step.last, True) if step.above is None else (step.above, False)
        first_in: First = ""
        load: Load = ""
        next_shows = True
        if step.delete:
            if self._asks_before_delete(name, step):
                first_in, next_shows = "delete", False
        else:
            if not self._copied and any(self._unread_comments(name, step)):
                first_in = "load"
            load = "alt" if self._holds_step_copy() else "main"
            next_shows = self._copied
        # CLICK's name for the program is known if CLICK holds one of its rungs in a legacy
        # encoding. Otherwise the strip names it by its CSV.
        change = self._changes.get(name)
        known = next((item.program for item in change.legacy if item.program), "") if change else ""
        return ClickStep(
            click_program(name, known),
            number,
            total,
            first,
            last,
            kind=kind,
            insert_at=insert_at,
            insert_after=after,
            first_in_clicknick=first_in,
            load=load,
            next=next_shows,
            new=len(step.rungs),
        )

    def _whole_card(self, idx: int, name: str, rung_count: int) -> StepCard:
        """Return the card of a row whose program is copied whole."""
        title, where, notes, lines = self._whole_parts(idx, name, rung_count)
        return StepCard(title, where, self._message, tuple(notes), tuple(lines))

    def _whole_parts(
        self, idx: int, name: str, rung_count: int
    ) -> tuple[str, str, Sequence[str], Sequence[CardLine]]:
        """Return the title, the place, the notes and the lines of a whole program's card."""
        create = self._new_subroutine_lines(idx)
        if self._empty_whole(name, None):
            return self._empty_whole_parts(name, create)
        program = self._programs.get(name)
        skipped = self._skipped_in(name)
        count = rung_count
        if skipped and program is not None and program.rungs is not None:
            count = len(self._whole_program(name, program.rungs))
        rungs = _count_rungs(count)
        label = f"Load whole program ({rungs}{f', {skipped} skipped' if skipped else ''})"
        lines = self._copy_lines(f"The whole program ({rungs})", label, self._whole_placement(name))
        if self._matches_click(name):
            return (
                f"{name} already matches CLICK's last save",
                "Load it only to paste it again",
                (),
                lines,
            )
        if create:
            place = (
                "It is not in CLICK's last save"
                if self._click_compared
                else "It may not be in CLICK yet"
            )
            return f"Create {Path(name).stem} in CLICK and paste {rungs}", place, (), create + lines
        change = self._changes.get(name)
        if change is None or not (
            name in self._unplaced
            or ((change.before or change.unreadable) and name not in self._missing_in_click)
        ):
            return f"Paste {name} into CLICK", f"Whole program, {rungs}", (), lines
        notes = list(self._end_notes(name, None))
        if skipped:
            kept = "difference" if skipped == 1 else "differences"
            notes.append(
                f"The copy leaves the {skipped} skipped {kept} as CLICK has "
                f"{'it' if skipped == 1 else 'them'}."
            )
        counted = [_legacy_note(change)]
        if refusal := (
            _placeholder_refusal(name, change)
            or _dropped_refusal(name, change)
            or self._whole_refusal(name)
        ):
            counted.append(refusal)
        elif name in self._unplaced:
            notes.append(
                f"CLICK may hold rungs of {name} that you pasted and that ClickNick did not "
                "find in CLICK's last save. ClickNick cannot number the changed rungs, so it "
                f"copies {name} whole. To step through the changed rungs instead, save in "
                "CLICK first."
            )
        counted = [note for note in counted if note]
        if counted and (name in self._unplaced or self._pasted.get(name)):
            counted.append(_LAST_SAVE_NUMBERS)
        notes += [*counted, self._spacing_note(name, None)]
        if steps := self._copied_whole_for_steps(name):
            lines += (
                CardLine(
                    f"Stepping through the changed rungs would take {steps} steps, so it is "
                    f"copied whole. To step through them instead, click {_STEP_THROUGH}.",
                    _STEP_THROUGH,
                    "step_through",
                    numbered=False,
                ),
            )
        title = f"Replace all of {name} in CLICK with {rungs}"
        return title, "Whole program", [note for note in notes if note], lines

    def _empty_whole_parts(
        self, name: str, create: tuple[CardLine, ...]
    ) -> tuple[str, str, Sequence[str], Sequence[CardLine]]:
        """Return the parts of the card of a program that has no rungs in the folder."""
        if self._matches_click(name):
            return (
                f"{name} already matches CLICK's last save",
                "Neither has rungs",
                (),
                (self._next_line("to go on", current=True),),
            )
        notes = self._end_notes(name, None)
        title, where = f"Delete every rung of {name} in CLICK", "It has no rungs in this folder"
        if self._asks_before_delete(name, None):
            return (
                title,
                where,
                notes,
                (
                    CardLine(
                        f"{self._delete_line(name, None)}.",
                        self._delete_label(name, None),
                        "action",
                        current=True,
                    ),
                    self._next_line("after you delete them", enabled=False),
                ),
            )
        if create:
            lines = (*create, self._next_line("after CLICK has the subroutine"))
            return f"Create {Path(name).stem} in CLICK", where, (), lines
        delete = CardLine(f"In CLICK, {_select(1, None)}. Press {key('Delete')}.", current=True)
        return title, where, notes, (delete, self._next_line("after you delete them"))

    def _toggle_kept(self, name: str) -> None:
        """Keep a program only in CLICK, or delete it there after all."""
        if name in self._done:
            return
        self._flipped_in_click ^= {name}
        idx = self._current_idx
        if idx is not None and self._items[idx][0] == name:
            self._show_step()
        self._update_highlights()
        self._update_card()
        self._show_diff(keep_scroll=True)

    def _toggle_nicknames(self) -> None:
        """Take the folder's nicknames, or leave CLICK's as they are."""
        self._nicknames_skipped = not self._nicknames_skipped
        idx = self._current_idx
        if idx is not None and self._is_nickname_step(idx):
            self._copied = False
            self._show_step()
        self._update_highlights()
        self._update_card()
        self._show_diff(keep_scroll=True)

    def _stage_folder_nicknames(self) -> None:
        """Stage the folder's nicknames in the Address Editor and open it on them, ready to Sync."""
        store = self._get_project_store()
        if store is None or self._nickname_rows is None:
            if self._current_idx is not None:
                self._show_step()
            return
        plan = plan_nicknames(
            self._nickname_rows, store.visible_state, fields=self._nickname_fields
        )
        try:
            stage_nicknames(store, plan, f"Nicknames from {self._folder.name}")
        except Exception as exc:
            self._say(f"Could not stage the nicknames: {exc}")
            return
        self._refresh_nicknames()
        self._open_staged_nicknames()
        self._copied = True
        staged = f"Staged {plan.summary()}" if plan else "The nicknames are staged"
        self._message = f"{staged} in the Address Editor."
        self._update_highlights()
        self._update_card()
        self._show_diff(keep_scroll=True)

    def _needs_paste(self, name: str) -> bool:
        return (
            name not in self._done
            and not self._matches_click(name)
            and not self._all_skipped(name)
            and not self._left_out(name)
        )

    def _follow_in_list(self, idx: int) -> None:
        """Select the file of row *idx* in the list, and scroll its card into view."""
        if self._files.selected != idx:
            self._files.select(idx)
        self._files.see(idx)

    def _select_row(self, idx: int, *, block: int | None = None) -> None:
        """Make the row the current one, and show its difference *block*.

        If *block* is None, show the difference of the row's current step. The program's
        steps continue from where they stopped.
        """
        if idx < 0 or idx >= len(self._items):
            return
        name = self._items[idx][0]
        if name in self._done or self._left_out(name):
            return
        self._current_idx = idx
        self._copied = False
        # A click on the row loads the step's rungs again
        self._opened_at = None
        self._view_name = name
        step = self._current_step()
        self._view_block = block if block is not None else step.block if step is not None else 0
        self._follow_in_list(idx)
        self._update_highlights()
        self._update_card()
        self._show_step()
        self._show_diff()

    def _all_done(self) -> None:
        self._show_tags_sheet(False)
        self._current_idx = None
        self._copied = False
        self._files.select(None)
        self._update_highlights()
        self._message = ""
        self._update_card()

    def _done_card(self) -> StepCard:
        """Return the card for when no row is left to do."""
        if any(not self._kept(name) for name in self._only_in_click):
            title = "Every change has been made in CLICK."
        elif any(self._matches_click(name) for name, *_ in self._items if name != _TAGS_NAME):
            title = "Every changed program has been pasted."
        else:
            title = "All CSVs have been pasted."
        notes = []
        if self._tags_unsynced:
            rows = "row is" if self._tags_unsynced == 1 else "rows are"
            notes.append(
                f"On the Tags row, {self._tags_unsynced} {rows} not synced yet. Sync them "
                "before you save in CLICK."
            )
        if self._unsaved_pastes() or self._tags_synced:
            notes.append(
                "Save in CLICK now (Ctrl+S). If the save holds every change, this window closes."
            )
        kept = sum(1 for name in self._only_in_click if self._kept(name))
        if kept:
            programs = "program" if kept == 1 else "programs"
            notes.append(f"CLICK keeps {kept} {programs} that this folder does not have.")
        if left_out := self._left_out_names():
            files = "CSV file" if len(left_out) == 1 else "CSV files"
            verb = "is" if len(left_out) == 1 else "are"
            notes.append(f"{len(left_out)} {files} could not be read and {verb} left out.")
        return StepCard(title, message=self._message, notes=tuple(notes))

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def _advance_to_first_pending(self) -> None:
        for idx, (name, *_) in enumerate(self._items):
            if self._needs_paste(name):
                self._select_row(idx)
                return
        self._all_done()

    def _advance_to_next(self) -> None:
        if self._current_idx is None:
            self._advance_to_first_pending()
            return
        start = self._current_idx + 1
        # Search forward from current, then wrap
        for idx in list(range(start, len(self._items))) + list(range(0, start)):
            name = self._items[idx][0]
            if self._needs_paste(name):
                self._select_row(idx)
                return
        self._all_done()

    def _on_nicknames_changed(self) -> None:
        """Bring the nicknames row up to date after the Address Editor stages, syncs or discards."""
        self._update_highlights()
        idx = self._current_idx
        if idx is not None and self._is_nickname_step(idx):
            if not self._needs_paste(_NICKNAMES_NAME):
                self._advance_to_next()
                return
            if self._nickname_plans is not None and self._nickname_plans[0]:
                # The user discarded or undid the staging in the Address Editor, so there is
                # staging to do again
                self._copied = False
            if not self._copied:
                self._show_step()
            self._update_card()
        elif idx is None and self._needs_paste(_NICKNAMES_NAME):
            self._advance_to_first_pending()
            return
        if self._view_name == _NICKNAMES_NAME:
            self._show_diff(keep_scroll=True)

    # ------------------------------------------------------------------
    # The list of files
    # ------------------------------------------------------------------

    def _settled(self) -> bool:
        """Return whether CLICK's last save holds everything taken from the folder and no more.

        That includes the tags. They must be synced, and CLICK must have saved since the Sync.
        """
        return self._rungs_settled() and not self._tags_unsynced and not self._tags_synced

    def _rungs_settled(self) -> bool:
        """Return whether CLICK's last save holds every program and nickname taken, tags aside."""
        return (
            self._click_compared
            and all(self._kept(name) for name in self._only_in_click)
            and all(
                self._matches_click(name) or self._all_skipped(name) or self._left_out(name)
                for name in self._programs
            )
            and (
                self._nickname_path is None or self._nicknames_skipped or self._nicknames_in_click()
            )
        )

    def _skipped_edits_line(self) -> str:
        """Return a warning that a CLICK save can leave skipped workspace edits only in the backup."""
        skipped = self._skipped_count()
        if self._source_dir is None or not skipped:
            return ""
        what = "difference is an edit" if skipped == 1 else "differences are edits"
        return (
            f"{skipped} skipped {what} in the workspace source. If a CLICK save changes "
            "CLICK's program or nicknames, the workspace goes back to CLICK's version. "
            "Skipped edits then stay only in "
            f"backup/src/plc, and Options > {_RESTORE_EDITS.rstrip('.')} puts them back. "
            "For older backups, run clicknick-cli restore list."
        )

    def _update_notice(self) -> None:
        """Show a notice when the folder no longer holds what the window is still pasting.

        A CLICK save, or Reload from CLICK, regenerates the workspace. It removes
        ``csv_output/`` and sets ``src/plc`` back to what CLICK has. Skipped workspace
        edits are lost from ``src/plc`` the same way, so the notice warns of that too.
        """
        gone = bool(self._programs) and not any(
            program.path.is_file() for program in self._programs.values()
        )
        lines: list[str] = []
        if gone and not self._rungs_settled():
            if self._source_dir is None:
                lines.append(
                    "This folder's CSVs are gone. The window still holds them as read at "
                    f"{self._read_at} and can keep pasting them."
                )
            else:
                lines.append(
                    "ClickNick rebuilt the workspace from CLICK's last save, and that save "
                    "does not hold every change from this window. This window still holds the "
                    "proposal exported at "
                    f"{self._read_at} and can keep pasting it.\n"
                    "The edited source is kept in backup/src/plc. To work on it again, choose "
                    f"Options > {_RESTORE_EDITS.rstrip('.')}. For older backups, run "
                    "clicknick-cli restore list."
                )
        elif skipped := self._skipped_edits_line():
            lines.append(skipped)
        if left_out := self._left_out_names():
            verb = "is" if len(left_out) == 1 else "are"
            lines.append(
                f"{', '.join(left_out)} could not be read and {verb} left out. CLICK keeps "
                "what it has. Fix the CSV and open the folder again to paste it."
            )
        self._notice = "\n".join(lines)
        self._show_notice()
        self._fit_later()

    def _notice_start(self) -> str:
        """Return the start of the notice for a low window, or all of it if it is short."""
        first = self._notice.split("\n")[0].split(". ")[0].rstrip(".")
        return f"{first}.{_MORE}" if len(self._notice) > len(first) + 1 else self._notice

    def _low(self) -> bool:
        return self.winfo_height() <= self._px(_LOW_WINDOW)

    def _show_notice(self) -> None:
        """Show the notice, or its start if the window is low and the user did not open it."""
        if not self._notice:
            self._notice_bar.pack_forget()
            return
        start = self._low() and not self._notice_open
        self._notice_bar.show(self._notice_start() if start else self._notice)
        self._notice_bar.pack(fill=tk.X, pady=(0, 5), after=self._header)

    def _on_notice(self) -> None:
        """Open or close the notice. A high window always shows it open."""
        if not self._low():
            return
        self._notice_open = not self._notice_open
        self._show_notice()
        self._fit_later()

    def _toggle(self, name: str, block: int) -> None:
        """Take a difference that was skipped, or skip one that was taken."""
        change = self._choosable(name)
        if change is None or block >= len(change.differences):
            return
        self._view_name, self._view_block = name, block
        if self._locked(name, block):
            if self._pasted_already(name, block):
                why = "That difference is already pasted into CLICK, so you can no longer skip it"
            else:
                why = f"{name} is marked done, so you can no longer take or skip its differences"
            self._say(why)
            self._show_diff(keep_scroll=True)
            return
        flipped = self._skipped_of(name) ^ {change.differences[block]}
        idx = self._current_idx
        here = idx is not None and self._items[idx][0] == name
        copied_stays = False
        if here and self._maybe_pasted():
            step = self._current_step()
            skipped = self._skipped_of(name)
            self._skipped[name] = flipped
            copied_stays = step is not None and self._current_step() == step
            self._skipped[name] = skipped
            if not copied_stays:
                stay = step is not None and step.block != block
                if not self._settle_copy(stay=stay):
                    if self.winfo_exists():
                        self._show_diff(keep_scroll=True)  # The Keep buttons show the choice again
                    return
                if self._locked(name, block):
                    self._show_diff(keep_scroll=True)  # Its paste is in CLICK
                    return
        self._skipped[name] = flipped
        self._basis[name] = change
        idx = self._current_idx
        if here and not copied_stays and idx is not None:
            self._show_step()
        self._update_notice()
        self._update_highlights()
        self._update_card()
        self._show_diff(keep_scroll=True)

    def _go_to_difference(self, offset: int) -> None:
        """Show the next (+1) or previous (-1) difference, crossing into other programs.

        If the current step is copied, the user is mid-paste. Its row then stays current.
        """
        differences = self._all_differences()
        if not differences:
            return
        here = self._viewed_difference(differences)
        if here is not None:
            position = (here + offset) % len(differences)
        else:
            position = 0 if offset > 0 else len(differences) - 1
        name, block = differences[position]
        idx = next(index for index, (item, *_) in enumerate(self._items) if item == name)
        if name in self._done or idx == self._current_idx or self._maybe_pasted():
            # Only the view moves
            self._view_name, self._view_block = name, block
            self._show_diff()
        else:
            self._select_row(idx, block=block)

    def _on_gutter(self, block: int) -> None:
        """Take or skip the difference whose rung number was clicked."""
        if self._choosable(self._view_name) is not None and self._view_name is not None:
            self._toggle(self._view_name, block)

    def _on_go_to_step(self) -> None:
        """Show the current step again, after a look at another difference or row."""
        if self._current_idx is None:
            return
        step = self._current_step()
        self._view_name = self._items[self._current_idx][0]
        self._view_block = step.block if step is not None else 0
        self._follow_in_list(self._current_idx)
        self._show_diff()

    def _taken(self) -> bool | None:
        """Return whether the difference, the nicknames or the delete shown is taken.

        Return None if the panes show nothing that the user can take or skip.
        """
        name = self._view_name
        if name == _NICKNAMES_NAME:
            return not self._nicknames_skipped
        if name in self._only_in_click:
            return not self._kept(name)
        change = self._choosable(name)
        if change is None or name is None or self._view_block >= len(change.differences):
            return None
        return change.differences[self._view_block] not in self._skipped_of(name)

    def _on_take(self) -> None:
        """Take or skip what the panes show, as the user chose with Keep on a pane's heading.

        Keep on the right pane takes the difference, the nicknames or the delete. Keep on the
        left pane skips it, and CLICK stays as it is. A click on the side already kept does
        nothing.
        """
        taken = self._taken()
        if taken is None or taken == self._take_var.get():
            return
        if self._view_name == _NICKNAMES_NAME:
            self._toggle_nicknames()
        elif self._view_name in self._only_in_click:
            self._toggle_kept(self._view_name)
        elif self._view_name is not None:
            self._toggle(self._view_name, self._view_block)

    def _populate_list(self) -> None:
        self._nick_lbl.configure(text="nicknames.csv found" if self._nickname_path else "")
        self._show_compare_note(self._compare_note)
        self._update_notice()
        self._update_highlights()
        self._update_card()
        if self._view_name not in {name for name, *_ in self._items}:
            self._view_name = None
        self._show_diff()

    # ------------------------------------------------------------------
    # Clipboard
    # ------------------------------------------------------------------

    def _copy_rungs(
        self, idx: int, step: PasteStep | None, *, checked: str = "", opening: bool = False
    ) -> bool:
        """Load a program onto the clipboard, or just the rungs of *step*.

        *checked* is the card's message after a check of the user's copy in CLICK matched. The
        user is then in CLICK, so the load asks nothing, and a large paste is a line of the
        message, not a box. *opening* is set when the step just opened (_load_on_open). That
        load asks nothing and says nothing if it fails. Return whether the clipboard now holds
        the rungs.
        """
        name = self._items[idx][0]
        program = self._programs.get(name)
        change = self._changes.get(name)
        group = step.rungs if step is not None else None
        try:
            if program is None or program.rungs is None:
                raise ValueError(program.error if program else "it is not in this folder")
            refusal = (
                _placeholder_refusal(name, change) or _dropped_refusal(name, change)
                if change is not None
                else ""
            )
            if refusal:
                raise ValueError(refusal)
            if group is None:
                rungs = self._whole_program(name, program.rungs)
            else:
                # A step's rung numbers count the folder's rungs, not CLICK's
                rungs = [
                    program.rungs[number - 1]
                    for number in group
                    if 1 <= number <= len(program.rungs)
                ]
            if not rungs:
                raise ValueError("there are no rungs to copy")
            if group is None and (refusal := self._whole_refusal(name)):
                raise ValueError(refusal)
            click_hwnd = self._get_click_hwnd()
            if opening and not click_hwnd:
                return False
            if click_hwnd is None:
                # The copy depends on the CLICK window it goes into and on that CLICK's version
                self._say(
                    "Not connected to CLICK. Connect to the CLICK window to paste into, "
                    "then load the rungs again"
                )
                return False
            if not (checked or opening) and not self._agrees_to_lose_comments(name, step):
                return False
            result = prepare_rungs_load(
                rungs,
                click_v4=is_click_v4(click_hwnd),
                mdb_path=self._get_mdb_path(),
                show_nicknames=self._show_nicks_var.get(),
                first_rung=group[0] if group else 1,
            )
            copy_to_clipboard(result.payload, owner_hwnd=click_hwnd)
            self._replaced_at = None
        except RuntimeError as exc:
            # Only ladder/clipboard.py raises RuntimeError here, and its errors name what failed
            if not opening:
                self._say(str(exc))
            return False
        except Exception as exc:
            if not opening:
                self._say(f"Could not load {name}: {exc}")
            return False

        self._copied = True
        self._opened_copy = opening
        self._copy_seq = clipboard_sequence()
        what = name if group is None else f"{_count_rungs(len(group))} of {name}"
        msg = ""
        if result.addresses_inserted:
            count = result.addresses_inserted
            addresses = "address" if count == 1 else "addresses"
            msg = f"Added {count} missing {addresses} to CLICK's database."
        elif result.mdb_error:
            msg = f"Could not add the rungs' addresses to CLICK's database: {result.mdb_error}"
        if checked or opening:
            large = (
                f"{what} has {result.rung_count} rungs. Pasting this might take a while, and "
                "CLICK may freeze until it finishes."
                if result.rung_count >= _SLOW_PASTE_RUNGS
                else ""
            )
            # The step that opened keeps the message that it shows
            first = checked or self._message
            self._say("\n".join(part for part in (first, msg, large) if part))
            return True
        self._say(msg)
        if result.rung_count >= _SLOW_PASTE_RUNGS:
            self._ask(
                messagebox.showinfo,
                "Large paste",
                f"{what} has {result.rung_count} rungs.\n\n"
                "Pasting this might take a while, and CLICK may freeze until it finishes.",
                parent=self,
            )
        return True

    # ------------------------------------------------------------------
    # The Ctrl+C check of the selection in CLICK
    # ------------------------------------------------------------------

    def _check_step(self) -> tuple[str, PasteStep] | None:
        """Return the current row and step if the card asks the user to check with Ctrl+C.

        The card asks only while it shows the current step's lines, and only for a step that
        pastes over or deletes rungs that the user selects. A whole program, a paste into a
        program with no rungs, and a delete that first asks about a comment have no check.
        Nothing is checked while a message box is open (_ask). Tk runs its timers then, and
        the step may change when the box closes.
        """
        idx = self._current_idx
        if idx is None or self._questions or self._is_nickname_step(idx):
            return None
        name = self._items[idx][0]
        step = self._current_step()
        if (
            step is None
            or name not in self._changes
            or self._rest_skipped(name)
            or self._view_name != name
            or self._view_block != step.block
            or not _offers_check(step)
            or self._asks_before_delete(name, step)
        ):
            return None
        return name, step

    def _matched_here(self) -> bool:
        """Return whether a check of the user's copy matched the current step."""
        return self._matched_at is not None and self._matched_at == self._place()

    def _in_click(self) -> dict[str, list[Rung] | None]:
        """Return every program that CLICK may hold now, with its rungs as CLICK holds them.

        A program is None if ClickNick does not know its rungs in CLICK:

        - The folder's CSV could not be read (_left_out), so ClickNick did not read CLICK's.
        - CLICK holds pastes of it that ClickNick cannot place (_unplaced).
        - ClickNick cannot read all of CLICK's copy (``unreadable``).

        A program in the folder that CLICK lacks has no rungs until it is pasted. A program
        only in CLICK keeps its rungs even after its row is done, because the user may keep
        it, or may not have deleted it yet.
        """
        programs: dict[str, list[Rung] | None] = {}
        for name, change in self._changes.items():
            if name in self._unplaced or change.unreadable:
                programs[name] = None
            else:
                skipped = frozenset(change.differences) - self._pasted.get(name, frozenset())
                programs[name] = change.merged(skipped)
        for name, change in self._only_in_click.items():
            programs[name] = None if change.unreadable else list(change.before)
        for name in self._left_out_names():
            programs[name] = None
        return programs

    def _copy_and_paste(self, label: str, *, question: bool = False) -> str:
        """Say how to load the step's rungs here and paste them, after "Then " or "Then, ".

        *label* is the text of the button Load rungs. *question* says that the button first
        asks about a comment that ClickNick could not read.
        """
        click = f'click "{label}" here'
        if question:
            return f"{click}, and answer the question. Then press {key('Ctrl+V')}"
        return f"{click}, and press {key('Ctrl+V')}"

    def _on_click_copy(self) -> None:
        """Check the rungs that the user copied in CLICK against the current step.

        Only a match (Outcome.MATCH) of a step that pastes puts the step's rungs on the
        clipboard, as Load rungs does. Every other result leaves the clipboard as CLICK left it.
        Say on the card what the check found.
        """
        if self._questions:
            # The step may change when the box closes. _ask says on the card that the copy
            # was not checked.
            self._copy_dropped = True
            return
        target = self._check_step()
        if target is None or self._current_idx is None:
            return
        name, step = target
        idx = self._current_idx
        try:
            data = read_from_clipboard()
        except Exception:
            # The copy was replaced, or another program holds the clipboard open
            self._say(
                f"ClickNick could not read the clipboard. Press {key('Ctrl+C')} in CLICK again."
            )
            return
        program = self._programs[name].rungs or ()
        new = [program[number - 1] for number in step.rungs if number <= len(program)]
        selected = step.over or step.delete
        others = self._in_click()
        held = others.pop(name, None)
        if held is None:
            return  # _check_step leaves out a program that ClickNick does not know
        check = check_copy(
            decode_copied(data),
            held,
            selected,
            new,
            ignore_spacing=self._ignore_spacing_var.get(),
            # The user may have copied the same rungs in another program
            others=others,
        )
        matched = check.outcome is Outcome.MATCH
        label = load_label(len(step.rungs))
        # Copy asks a question first, and a box must not open while the user is in CLICK
        asks = any(self._unread_comments(name, step))
        by_eye = "Compare the selection with the red rungs by eye."
        if step.delete:
            then = f"Press {key('Delete')}."
            unsure = f"Then press {key('Delete')}."
            by_eye += f" Then press {key('Delete')}."
        else:
            then = f"The new rungs are on the clipboard. Press {key('Ctrl+V')}."
            if asks:
                steps = self._copy_and_paste(label, question=True)
                then = f"{steps[:1].upper()}{steps[1:]}."
            unsure = f"Then {self._copy_and_paste(label, question=asks)}."
            by_eye += f" {unsure}"
        message = check_text(
            check,
            selected,
            verb="deletes" if step.delete else "replaces",
            program=name,
            empty=_new_empty_rung(step),
            then=then,
            unsure=unsure,
            by_eye=by_eye,
        )
        self._matched_at = self._place() if matched else None
        self._checked = (
            self._place(),
            _CHECK_MARKS[check.outcome],
            short_check_text(check, selected, empty=_new_empty_rung(step)),
            message,
        )
        if matched and step.rungs and not asks:
            # _copy_rungs says why if the copy fails
            self._copy_rungs(idx, step, checked=message)
            return
        if check.outcome is Outcome.PASTED:
            # CLICK copied the step's new rungs, so the clipboard holds them, and CLICK may
            # hold the paste. As after Load rungs, Next is on, and leaving the step asks first.
            self._copied = True
            self._copy_seq = clipboard_sequence()
            self._replaced_at = None
        else:
            # The clipboard now holds the user's copy, not the step's new rungs
            self._replaced_at = self._place()
        self._say(message)

    # ------------------------------------------------------------------
    # New subroutine in CLICK
    # ------------------------------------------------------------------

    def _finish_add_subroutine(self, msg: str) -> None:
        self._adding_subroutine = False
        self._say(msg)
        self._update_card()

    def _new_subroutine_lookup_failed(self, exc: Exception) -> None:
        self._finish_add_subroutine(
            f"Could not look for CLICK's {_NEW_SUB_TITLE} window: {exc}. Try again"
        )

    def _fill_new_subroutine(self, dialog: int, sub_name: str) -> None:
        if WIN32.set_control_text(dialog, _NEW_SUB_NAME_CONTROL, sub_name):
            msg = (
                f'Named the new subroutine "{sub_name}" in CLICK.\n'
                "Click OK there. Then load the program here, and paste it into the new "
                "subroutine"
            )
        else:
            msg = (
                f"ClickNick could not type the name into CLICK's {_NEW_SUB_TITLE} window. "
                f'Type "{sub_name}" there yourself'
            )
        self._finish_add_subroutine(msg)

    def _wait_for_new_subroutine(self, pid: str, sub_name: str, remaining_ms: int) -> None:
        if not self.winfo_exists():
            return
        try:
            dialog = WIN32.find_process_window(pid, _NEW_SUB_TITLE)
        except Exception as exc:
            self._new_subroutine_lookup_failed(exc)
            return
        if dialog:
            self._fill_new_subroutine(dialog, sub_name)
        elif remaining_ms <= 0:
            self._finish_add_subroutine(
                f"CLICK did not open {_NEW_SUB_TITLE}.\n"
                "Click in CLICK's ladder editor (close any open dialogs), then try again"
            )
        else:
            self.after(
                _DIALOG_POLL_MS,
                lambda: self._wait_for_new_subroutine(
                    pid, sub_name, remaining_ms - _DIALOG_POLL_MS
                ),
            )

    def _send_new_subroutine_key(self, pid: str, sub_name: str) -> None:
        if not self.winfo_exists():
            return
        # Ctrl+U goes to the window in front, so check that CLICK is in front
        if WIN32.get_foreground_pid() != pid:
            self._finish_add_subroutine("Could not bring CLICK to the front. Try again")
            return
        WIN32.send_ctrl_key("U")
        self._wait_for_new_subroutine(pid, sub_name, _DIALOG_TIMEOUT_MS)

    def _on_add_subroutine(self) -> None:
        """Open CLICK's New Subroutine Program (Ctrl+U) and fill in the row's name."""
        idx = self._current_idx
        if idx is None or self._adding_subroutine or not self._can_add_subroutine(idx):
            return
        hwnd = self._get_click_hwnd()
        pid = WIN32.get_pid(hwnd) if hwnd else ""
        if not pid:
            self._say("No CLICK window found. Connect to CLICK first")
            return
        sub_name = Path(self._items[idx][0]).stem
        self._adding_subroutine = True
        self._update_card()
        try:
            dialog = WIN32.find_process_window(pid, _NEW_SUB_TITLE)
        except Exception as exc:
            self._new_subroutine_lookup_failed(exc)
            return
        if dialog:  # The dialog is already open, so only fill it in
            WIN32.activate(dialog)
            self._fill_new_subroutine(dialog, sub_name)
            return
        WIN32.activate(hwnd)
        self.after(_ACTIVATE_DELAY_MS, lambda: self._send_new_subroutine_key(pid, sub_name))

    def _perform_action(self, idx: int) -> None:
        """Copy the row's rungs, or stage its nicknames."""
        if self._items[idx][0] == _TAGS_NAME:
            if self._tags_unsynced:
                self._sync_tags()
            else:
                self._skip_tags()
        elif self._is_nickname_step(idx):
            if self._nicknames_staged():
                self._open_staged_nicknames()
                self._copied = True
                self._update_card()
            else:
                self._stage_folder_nicknames()
        else:
            self._copy_rungs(idx, self._current_step())

    def _same_rungs(self, name: str, earlier: Sequence[Rung] | None) -> bool:
        """Return whether the folder has the program as it was when its rungs were *earlier*.

        The comment spacing counts if the option is off, or if ClickNick pasted the program
        whole because it cannot read all of CLICK's copy (``compare_rungs``).
        """
        change = self._changes.get(name)
        ignore = self._ignore_spacing_var.get() and not (change is not None and change.unreadable)
        return _compared(earlier, ignore_spacing=ignore) == _compared(
            self._programs[name].rungs, ignore_spacing=ignore
        )

    def _start(
        self,
        select: str | None = None,
        *,
        keep_done: bool = False,
        copied: tuple[object, ...] | None = None,
    ) -> None:
        """Read the folder, compare it with CLICK, and begin at *select* or the first step.

        If *keep_done* is set, programs marked done stay done when the folder still has
        the same rungs for them, and what was pasted is carried into the new comparison
        (_carry_pasted). Otherwise both are forgotten. Skipped differences stay skipped
        either way. *copied* is the _work of a step that was copied and not yet finished with
        "Next". If that step is still there, the window stays on it (_keep_copy).
        """
        previous = self._programs
        previous_only_in_click = set(self._only_in_click)
        copy_seq = self._copy_seq
        self._scan_folder()
        if keep_done:
            self._done = {
                name
                for name in self._done
                if (
                    name in previous
                    and name in self._programs
                    and self._same_rungs(name, previous[name].rungs)
                )
                # A deletion marked done stays done while the folder still lacks it
                or (name in previous_only_in_click and name not in self._programs)
            }
        else:
            self._done.clear()
            self._forget_progress()
        self._current_idx = None
        self._copied = False
        self._compare_with_click()
        self._done -= previous_only_in_click - set(self._only_in_click)
        if copied is not None and self._keep_copy(copied):
            self._copy_seq = copy_seq  # The clipboard may still hold the step's rungs
            self._populate_list()
            self._drop_kept_line()
            if select is not None:
                self._say_why_kept(select)
            return
        self._populate_list()
        wanted = None if select is None else select.casefold()
        for idx, (name, *_) in enumerate(self._items):
            if name.casefold() == wanted:
                self._select_row(idx)  # It does nothing for a row that is done or left out
                break
        if self._current_idx is None:
            self._advance_to_first_pending()

    def _pasted_message(self) -> str:
        """Return what the window did, for when a CLICK save holds all of it and it closes."""
        skipped = self._skipped_count()
        if not skipped:
            sentences = ["CLICK saved everything from Review Changes"]
        else:
            stays = "difference stays" if skipped == 1 else "differences stay"
            sentences = [
                "CLICK saved everything that you took in Review Changes",
                f"{skipped} skipped {stays} as CLICK has {'it' if skipped == 1 else 'them'}",
            ]
            if self._source_dir is not None:
                sentences.append("Skipped edits are in backup/src/plc")
                sentences.append("For older backups, run clicknick-cli restore list")
        if left_out := self._left_out_names():
            verb = "was" if len(left_out) == 1 else "were"
            sentences.append(f"{', '.join(left_out)} could not be read and {verb} left out")
        return ". ".join(sentences)

    def _close_if_settled(self, was_pending: bool) -> bool:
        """Close the window once CLICK holds the last of what was left to do.

        Return whether the window closed.
        """
        if not was_pending or not self._settled():
            return False
        if self._on_pasted is not None:
            self._on_pasted(self._pasted_message())
        self.destroy()
        return True

    # ------------------------------------------------------------------
    # Following the program in CLICK
    # ------------------------------------------------------------------

    def _on_saved_program_changed(self, program: SavedProgram) -> None:
        """Bring the rows up to date with what CLICK now has."""
        new_project = (
            program.session is not None
            and self._project_session is not None
            and program.session is not self._project_session
        )
        if program.session is not None:
            self._project_session = program.session
        if new_project:
            # The pastes and the choices belong to the other project, so forget them.
            self._done.clear()
            self._forget_choices()
            self._viewed.clear()
            self._current_idx = None
            self._copied = False
            self._save_count = None  # Each project counts its own saves
            self._done_unchecked = False
        elif program.building and self._changes:
            # CLICK saved: keep the rows until the new CSVs are ready.
            self._saved_program = program
            self._show_compare_note(program.note)
            return

        old_steps = self._current_steps()
        old_work = self._work()
        old_count = self._save_count
        current = self._items[self._current_idx][0] if self._current_idx is not None else None
        # was_pending is True only if ClickNick had compared with CLICK and something was left
        # to do. If ClickNick could not read CLICK's program, nothing counts as pending.
        was_pending = self._click_compared and not self._settled()
        self._compare_with_click()
        # The rows only in CLICK may have changed, so find the current row again by its name
        self._current_idx = next(
            (idx for idx, (name, *_) in enumerate(self._items) if name == current), None
        )
        if not new_project and self._close_if_settled(was_pending):
            return
        self._populate_list()
        steps = self._current_steps()
        row = self._items[self._current_idx][0] if self._current_idx is not None else None
        # A step with the same numbers is another step if its rungs in CLICK changed
        changed = steps != old_steps or (bool(steps) and self._copied and self._work() != old_work)
        if changed and (steps or (row is not None and self._needs_paste(row))):
            # The steps changed. If CLICK's save holds all of the row, the row stays as it is
            # until "Next". If the step that was copied is still the current one, the save does
            # not hold it. The user may have pasted it since, so it stays copied. If the save
            # holds the copied step, the steps cover what is left. Otherwise CLICK may hold the
            # paste, although the save does not show it. For example, the user saved before the
            # paste, the workspace build failed, or nothing was connected for a moment.
            # Rungs that ClickNick loaded as the step opened, and that CLICK has not seen, are
            # not in CLICK. The step then opens again below.
            if self._under_way() and self._work() == old_work:
                if steps and self._view_name == row:
                    self._view_block = steps[0].block
                    self._show_diff(keep_scroll=True)
            elif self._under_way():
                self._copied = False
                saved = old_count is not None and self._save_count != old_count
                if row is not None and not (saved and self._save_holds(old_work)):
                    self._note_unplaced(row)
                    self._populate_list()
        if self._current_idx is None:
            self._copied = False  # The row that was copied is gone
        if self._under_way():
            return  # The user is mid-paste, so the row stays current until "Next"
        idx = self._current_idx
        if idx is None or not self._needs_paste(self._items[idx][0]):
            self._advance_to_first_pending()
        elif changed:
            self._select_row(idx)
        else:
            self._update_card()

    def _watch_saved_program(self) -> None:
        if not self.winfo_exists():
            return
        try:
            self._follow_saved_program()
        finally:
            # An error must not stop the window from following CLICK
            if self.winfo_exists():
                self._watch = self.after(_WATCH_INTERVAL_MS, self._watch_saved_program)

    def _follow_saved_program(self) -> None:
        """Bring the window up to date if CLICK's last save, the nicknames or the tags changed."""
        # Follow the data that the Address Editor loads in place of the store before
        self._nicknames_store()
        # Pick up nicknames that the user staged, Synced or discarded in the Address Editor
        was_pending = self._click_compared and not self._settled()
        nicknames = self._refresh_nicknames()
        tags = self._refresh_tags()
        if nicknames or tags:
            # A Sync of the tags does not close the window, because CLICK must save them first
            if nicknames and self._close_if_settled(was_pending):
                return
            if nicknames:
                self._on_nicknames_changed()
            if tags:
                self._on_tags_changed()
        program = self._get_saved_program()
        if program != self._saved_program:
            self._on_saved_program_changed(program)

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_file_select(self, row: int) -> None:
        """Show the file that the user picked in the list, and make it current if it has steps."""
        if 0 <= row < len(self._items):
            name = self._items[row][0]
            if name in self._done or self._left_out(name):
                # The row is not a step any more, but the user can still read its difference
                self._view_name, self._view_block = name, 0
                self._show_diff()
            elif self._settle_copy():
                self._select_row(row)
            elif self._current_idx is not None and self.winfo_exists():
                self._follow_in_list(self._current_idx)

    def _finish_step(self, name: str, step: PasteStep) -> None:
        """Record that *step* is done in CLICK, and its difference with it."""
        change = self._changes[name]
        self._basis[name] = change
        self._pasted[name] = self._pasted.get(name, frozenset()) | {change.differences[step.block]}

    def _record_whole_paste(self, name: str) -> None:
        """Record that CLICK holds the whole program as copied.

        Every difference that is not skipped then counts as pasted. If there is no
        comparison for the program, or ClickNick cannot read all of CLICK's copy, the steps
        cannot be numbered from what CLICK holds. The program then goes into _unplaced.
        """
        change = self._changes.get(name)
        if change is None or change.unreadable:
            self._pasted.pop(name, None)
            self._unplaced.add(name)
            return
        self._pasted[name] = frozenset(change.differences) - self._skipped_of(name)
        self._unplaced.discard(name)
        self._basis[name] = change

    def _on_action(self) -> None:
        """Handle the main action button (Load, Stage nicknames, or Next)."""
        idx = self._current_idx
        if idx is None:
            return
        name = self._items[idx][0]
        step = self._current_step()
        if self._rest_skipped(name):
            # The button says "Next". CLICK keeps what it has, and a program that was partly
            # pasted is marked done.
            if self._pasted.get(name):
                self._done.add(name)
            self._advance_to_next()
            return
        if self._asks_before_delete(name, step):
            if self._delete_waits_for_main(name):
                return  # The button is disabled until main's steps are done
            # The user has not deleted the rungs in CLICK yet, so ask before they do
            if self._agrees_to_lose_comments(name, step):
                self._copied = True
                self._update_card()
                self._show_step()
            return
        if (
            not self._copied
            and not self._nothing_to_copy(step)
            and not self._empty_whole(name, step)
            and name not in self._only_in_click
        ):
            # The button says "Load ..." or "Stage nicknames"
            self._perform_action(idx)
            return
        if step is not None:
            self._finish_step(name, step)
            next_step = self._current_step()
            if next_step is not None:
                # The button says "Next". Go to the row's next step.
                self._copied = False
                self._view_name, self._view_block = name, next_step.block
                self._update_card()
                self._show_step()
                self._show_diff()
                return
        # "Next": mark the row done and advance. The nicknames are done once CLICK's
        # database has them (_matches_click), not when they are staged.
        if not self._is_nickname_step(idx) and name != _TAGS_NAME:
            if step is None:
                self._record_whole_paste(name)
            self._done.add(name)
        self._advance_to_next()

    def _on_load(self) -> None:
        """Load the current step's new rungs onto the clipboard, at a click on Load rungs.

        If the load loses a comment that ClickNick could not read, it asks first (_ask).
        """
        idx = self._current_idx
        step = self._current_step()
        if idx is None or step is None or not step.rungs or self._questions:
            return
        self._copy_rungs(idx, step)

    def _on_strip_press(self, command: str) -> None:
        """Do what a button on the strip on CLICK's ladder grid does: Load rungs or Next.

        The strip draws its buttons from the card. Its buttons do only what the card offers
        now, because the step can change before the click.
        """
        if self._questions or not self.winfo_exists():
            return
        step = self._card().click
        if step is None:
            return
        if command == "load" and step.load:
            self._on_load()
        elif command == "next" and step.next:
            self._on_action()

    def _on_copy_mode(self) -> None:
        """Save the Copy switch's setting, and show the current row's step under that setting.

        What was pasted stays pasted, because the steps are numbered from what CLICK holds. If
        the current step is copied and the switch would change it, ask first. The switch moves
        back if the user cancels.
        """
        whole = self._copy_whole_var.get()
        step = self._current_step()
        self._copy_whole_var.set(self._copy_whole_shown)
        if self._maybe_pasted() and self._current_step() != step and not self._settle_copy():
            return
        self._copy_whole_var.set(whole)
        self._copy_whole_shown = whole
        _save_copy_whole(whole)
        if self._maybe_pasted():
            return  # The switch does not change the step that was copied
        idx = self._current_idx
        if idx is not None:
            self._select_row(idx)

    def _flip_refusal(self) -> str:
        """Return why the comment spacing option may not be flipped now, or an empty string.

        A flip forgets what was pasted, so CLICK must not hold pastes that it has not saved.
        """
        if self._unsaved_pastes():
            return (
                "CLICK may hold rungs that you pasted from this window and have not saved. "
                f"Save in CLICK first, then change {_IGNORE_SPACING}."
            )
        if self._under_way() or self._adding_subroutine:
            return (
                'A step is under way. Finish it and click "Next" first. If you copied rungs '
                "but have not pasted them, click their row again instead."
            )
        return ""

    def _has_choices(self) -> bool:
        """Return whether the user would lose skips, other choices or done marks in a flip."""
        return (
            bool(self._done)
            or any(self._skipped.values())
            or bool(self._step_through)
            or bool(self._flipped_in_click)
            or self._nicknames_skipped == self._source.takes_nicknames
        )

    def _on_ignore_spacing(self) -> None:
        """Start the review over under the comment spacing option's setting.

        The same rungs are compared again, and no file is read. If the flip is refused, or
        the user cancels it, nothing changes.
        """
        ignore = self._ignore_spacing_var.get()
        # A CLICK save can be compared while the question is open, so the option keeps its
        # setting until the answer.
        self._ignore_spacing_var.set(not ignore)
        if refusal := self._flip_refusal():
            # The status line keeps the step that the user is on
            self._ask(messagebox.showinfo, _IGNORE_SPACING, refusal, parent=self)
            return
        if self._has_choices():
            agreed = self._ask(
                messagebox.askokcancel,
                _IGNORE_SPACING,
                "Changing this option starts the review over. It clears your skips, other "
                "choices and done marks. Nothing changes in CLICK.",
                default=messagebox.CANCEL,
                parent=self,
            )
            # The save that settles everything closes the window, also under the question
            if not agreed or not self.winfo_exists():
                return
        self._ignore_spacing_var.set(ignore)
        for changes in (self._changes, self._only_in_click):
            for name, change in changes.items():
                changes[name] = recompare(change, ignore_spacing=ignore)
        self._done.clear()
        self._forget_choices()
        self._viewed.clear()
        self._view_name, self._view_block = None, 0
        self._current_idx = None
        self._populate_list()
        self._advance_to_first_pending()

    def _on_step_through(self) -> None:
        """Step through the current program's changed rungs, though it has many steps."""
        idx = self._current_idx
        if idx is None or not self._settle_copy() or self._current_idx != idx:
            return
        self._step_through.add(self._items[idx][0])
        self._select_row(idx)

    def _on_difference_key(self, offset: int) -> str:
        self._go_to_difference(offset)
        return "break"

    def _show_compare_note(self, note: str) -> None:
        """Show what CLICK's program was compared with, or why there is nothing to compare.

        The reason can be long. It gets its own row, so that it pushes no button and no
        progress text out of the window.
        """
        if note and note != _COMPARED:
            self._compare_lbl.grid(row=1, column=0, columnspan=6, padx=0, sticky="w")
        else:
            self._compare_lbl.grid(row=0, column=1, columnspan=1, padx=(10, 0), sticky="")
        self._compare_lbl.configure(text=note)
        self._fit_timer.start()

    def _show_first_time_tips(self) -> None:
        """Show how to paste, once per user."""
        seen = _tips_seen_path()
        if not self.winfo_exists() or seen.exists():
            return
        self._ask(messagebox.showinfo, "First-Time Tips", _FIRST_TIME_TIPS, parent=self)
        try:
            seen.parent.mkdir(parents=True, exist_ok=True)
            seen.touch()
        except OSError:
            pass  # A settings write failure must not get in the way of pasting

    def _restart_question(self) -> str:
        """Return the question to ask before Restart forgets progress, or an empty string."""
        if not self._done and not self._unsaved_pastes() and not self._maybe_pasted():
            return ""
        question = (
            f"Clear progress for {len(self._done)} completed "
            f"{'program' if len(self._done) == 1 else 'programs'}?"
            if self._done
            else "Clear progress?"
        )
        if self._unsaved_pastes():
            question += (
                "\n\nCLICK holds rungs pasted from this window that it has not saved. "
                "Restart numbers the steps from CLICK's last save, as if those pastes were "
                "not there. Undo the pastes in CLICK first, or save in CLICK instead."
            )
        elif self._maybe_pasted():
            question += (
                "\n\nYou have not finished the current step. If you pasted or deleted its "
                "rungs, CLICK has not saved that. Restart numbers the steps from CLICK's last "
                "save, as if you had not done the step. Undo it in CLICK first, or save in "
                "CLICK instead."
            )
        return question

    def _on_restart(self) -> None:
        question = self._restart_question()
        if question and not self._ask(messagebox.askyesno, "Restart", question, parent=self):
            return
        self._start()

    def _on_refresh_source(self) -> None:
        """Copy the folder again from where it came from. The window then reloads on it."""
        if self._refresh_source is not None:
            self._refresh_source()

    # ------------------------------------------------------------------
    # Widget creation
    # ------------------------------------------------------------------

    def _create_widgets(self) -> None:
        # The size grip sits in the padding at the bottom-right corner. So the padding at
        # the right and at the bottom is at least as wide as the grip, and the grip covers
        # nothing.
        self._grip = ttk.Sizegrip(self)
        self._pad = self._px(10)
        self._pad_end = max(self._pad, self._grip.winfo_reqwidth(), self._grip.winfo_reqheight())
        main = self._main = ttk.Frame(
            self, padding=(self._pad, self._pad, self._pad_end, self._pad_end)
        )
        main.pack(fill=tk.BOTH, expand=True)

        # --- header ---
        header = self._header = ttk.Frame(main)
        header.pack(fill=tk.X, pady=(0, 5))
        # Says where the proposal comes from (_show_source)
        self._title_lbl = ttk.Label(header, font=("TkDefaultFont", 10, "bold"))
        self._title_lbl.grid(row=0, column=0, sticky="w")
        # A long title gives way. An empty column takes the room that is left.
        header.columnconfigure(0, weight=1)
        header.columnconfigure(3, weight=1000)
        # _show_source shows this button when the folder is a copy that can be made again
        self._refresh_btn = ttk.Button(header, command=self._on_refresh_source)
        self._compare_lbl = ttk.Label(header, text="", foreground="gray")
        self._nick_lbl = ttk.Label(header, text="", foreground="gray")
        self._nick_lbl.grid(row=0, column=2, padx=(10, 0))
        self._options_btn = ttk.Menubutton(header, text="Options")
        self._options_btn.grid(row=0, column=6, padx=(10, 0))
        ttk.Button(header, text="⟳ Restart", command=self._on_restart, width=10).grid(
            row=0, column=7, padx=(6, 0)
        )
        # Each time the menu opens, _sync_options sets which entries can be chosen
        self._options_menu = tk.Menu(
            self._options_btn, tearoff=False, postcommand=self._sync_options
        )
        self._options_btn.configure(menu=self._options_menu)

        # Shown under the header only while there is something to say (_update_notice)
        self._notice_bar = NoticeBar(main, self._on_notice)

        # The Copy setting chooses what a step copies for a program that CLICK already has.
        # With "Changed rungs", the steps go through the rungs that differ. With "Whole
        # program", a step copies a whole program. It opens as the user last left it.
        self._copy_whole_var = tk.BooleanVar(value=_read_copy_whole())
        for label, whole in ((_COPY_CHANGED, False), (_COPY_WHOLE, True)):
            self._options_menu.add_radiobutton(
                label=f"Copy: {label}",
                variable=self._copy_whole_var,
                value=whole,
                command=self._on_copy_mode,
            )
        self._options_menu.add_separator()
        self._show_nicks_var = tk.BooleanVar(value=True)
        self._options_menu.add_checkbutton(label=_SHOW_NICKNAMES, variable=self._show_nicks_var)
        # The option is on each time that the window opens
        self._ignore_spacing_var = tk.BooleanVar(value=IGNORE_COMMENT_SPACING)
        self._options_menu.add_checkbutton(
            label=_IGNORE_SPACING,
            variable=self._ignore_spacing_var,
            command=self._on_ignore_spacing,
        )
        # Puts the workspace's edits back from their backup
        self._options_menu.add_separator()
        self._options_menu.add_command(label=_RESTORE_EDITS, command=self._on_restore_edits)

        # The list of files is on the left, and the card and the panes are on the right. The
        # user can drag the divider between them.
        split = self._split = ttk.PanedWindow(main, orient=tk.HORIZONTAL)
        split.pack(fill=tk.BOTH, expand=True, pady=(0, 5))

        self._files = FileList(split, self._on_file_select)
        split.add(self._files, weight=0)

        # --- the card's heading line, the panes, and the full card and toolbar under them ---
        lower = self._lower = ttk.Frame(split)
        split.add(lower, weight=1)
        self._card_view = StepCardView(
            lower,
            {
                "action": self._on_action,
                "load": self._on_load,
                "new_subroutine": self._on_add_subroutine,
                "step_through": self._on_step_through,
                "go": self._on_go_to_step,
                "toggle": self._on_toggle_card,
                "notes": self._on_open_notes,
                "skip_tags": self._skip_tags,
            },
        )
        self._card_view.pack(fill=tk.X, pady=(0, 3))
        self._card_view.foot.pack(side=tk.BOTTOM, fill=tk.X, pady=(3, 0))
        self._progress_lbl = self._card_view.progress
        self.bind("<F1>", lambda _event: self._on_toggle_card())
        self._panes = RungPanesView(
            lower,
            self._on_gutter,
            self._on_more,
            on_copy_difference=self._copy_difference,
            can_copy_difference=self._can_copy_difference,
            on_keep=self._on_take,
            on_room=self._fill_panes,
        )
        self._panes.pack(fill=tk.BOTH, expand=True)
        # The Tags row shows the Address Editor's sheet here, in place of the panes
        self._tags_frame = ttk.Frame(lower)
        # True while the user keeps the right pane: the difference, the nicknames or the
        # delete is taken. The Keep buttons on the panes' headings set it.
        self._take_var = self._panes.keep
        # The toolbar starts with the controls that go through the differences
        bar = self._card_view.tools
        self._prev_btn = ttk.Button(
            bar, text="◀", width=3, command=lambda: self._go_to_difference(-1)
        )
        self._prev_btn.pack(side=tk.LEFT)
        self._bar_lbl = ttk.Label(bar, text="", width=16, anchor="center")
        self._bar_lbl.pack(side=tk.LEFT, padx=3)
        self._next_btn = ttk.Button(
            bar, text="▶", width=3, command=lambda: self._go_to_difference(1)
        )
        self._next_btn.pack(side=tk.LEFT)
        self._copy_btn = ttk.Button(bar, text="Copy Diff", command=self._copy_difference)
        self._copy_btn.pack(side=tk.LEFT, padx=(6, 0))
        # A narrow toolbar hides Copy Diff. The right-click menu on a rung still copies.
        self._card_view.spare.append(self._copy_btn)
        bind_tooltip(self._prev_btn, "Previous difference (Alt+Up, Shift+F7)")
        bind_tooltip(self._next_btn, "Next difference (Alt+Down, F7)")
        bind_tooltip(
            self._copy_btn,
            "Copy this difference as text. For a program copied whole, copy all its differences.",
        )
        # Grey labels in the toolbar's middle. They give up their width first.
        info = self._card_view.info_row
        info.columnconfigure(0, weight=1)
        info.columnconfigure(1, weight=1)
        self._detail_lbl = ShortLabel(info, text="", foreground=_MUTED, width=1)
        self._detail_lbl.grid(row=0, column=0, sticky="ew")
        self._review_lbl = ShortLabel(info, text="", foreground=_MUTED, width=1, anchor="e")
        self._review_lbl.grid(row=0, column=1, sticky="ew")
        for label in (self._detail_lbl, self._review_lbl):
            # A label that is cut short shows its whole text when the mouse rests on it. A
            # label with too little room hides, and the card's notes show its text instead.
            bind_tooltip(
                label, lambda label=label: label.whole if label.cut and not label.hidden else ""
            )
            self._card_view.add_info_label(label)
        for sequence, offset in (
            ("<Alt-Down>", 1),
            ("<Alt-Up>", -1),
            ("<F7>", 1),
            ("<Shift-F7>", -1),
        ):
            self.bind(sequence, lambda _e, offset=offset: self._on_difference_key(offset))

        split.bind("<ButtonRelease-1>", self._on_sash)
        self.bind("<Configure>", self._on_configure)
        self._grip.place(relx=1.0, rely=1.0, anchor="se")
        self._grip.lift()

    def _px(self, pixels: int) -> int:
        """Return *pixels* at 96 DPI as pixels of this screen."""
        return round(pixels * max(self.winfo_fpixels("1i") / 96, 1))

    def _least_wide(self) -> int:
        """Return the smallest width of the window.

        That is the padding at both sides, the list at _LIST_LEAST, the divider, and the card
        and the panes at _RIGHT_LEAST. A scaled screen draws larger text, so the width grows
        with the scale. The padding at the right is as wide as the size grip.
        """
        return self._pad + self._pad_end + self._px(_LIST_LEAST + _SASH + _RIGHT_LEAST)

    def _on_configure(self, event: tk.Event) -> None:
        if event.widget is self:
            self._fit_later()

    def _on_sash(self, _event: tk.Event) -> None:
        """Remember the width that the user gave the list."""
        self._list_width = self._split.sashpos(0)
        self._fit_later()

    def _fit_later(self) -> None:
        self._fit_timer.start()

    def destroy(self) -> None:
        self._drop_tags_sheet()
        if self._names_store is not None:
            self._names_store.remove_observer(self._on_names_changed)
            self._names_store = None
        self._names_timer.cancel()
        self._fit_timer.cancel()
        self._copy_watch.stop()
        if self._step_timer:
            self.after_cancel(self._step_timer)
            self._step_timer = ""
        self._click_strip.close()
        if self._watch:
            self.after_cancel(self._watch)
        if self._tips:
            self.after_cancel(self._tips)
        super().destroy()

    def _fit(self) -> None:
        """Set the list's width, then share the height between the card and the panes.

        Every red rung is in view, or the panes' strip says that one is not. So the panes get
        RungPanesView.least before anything but the card's title and lines. The card's notes
        and the notice shrink and scroll first, and then the panes shrink from _PANES_MIN.
        """
        if not self.winfo_exists():
            return
        self._show_notice()
        self.update_idletasks()
        self._fit_list()
        self.update_idletasks()
        width = self._lower.winfo_width()
        # The padding and the gaps between the parts
        gaps = self._pad + self._pad_end + 5 + 5 + 3 + 3
        room = self._main.winfo_height() - gaps - self._header.winfo_reqheight()
        rows = 0
        if self._notice:
            rows = self._notice_bar.needed()
            room -= self._notice_bar.height_of(1) + 5
        row = self._notice_bar.row
        # An open notice keeps three rows before the card's notes get their height
        kept = (min(rows, 3) - 1) * row if rows else 0
        panes_least = self._panes.least()
        panes = max(self._px(_PANES_MIN), panes_least)
        left = room - self._fit_card(width, room - panes - kept, room)
        extra = max(rows - 1, 0) * row
        panes = max(min(panes, left - extra), panes_least)
        if rows:
            extra = max(min(extra, left - panes) // row, 0) * row
            shown = 1 + extra // row
            self._notice_bar.set_rows(shown, scrolls=shown < rows)

    def _fit_list(self) -> None:
        """Set the width of the list.

        The list is as wide as the user dragged it. If the user did not drag it, the list is
        as wide as its longest file name or grey line, up to _LIST_MOST, while the card and
        the panes keep _RIGHT_ROOMY. In a narrower window the list shrinks first, down to
        _LIST_LEAST. The card and the panes always keep at least _RIGHT_LEAST.
        """
        split = self._split.winfo_width()
        sash = max(split - self._lower.winfo_width() - self._split.sashpos(0), 0)
        if self._list_width is None:
            wanted = self._files.wanted_width(self._px(_LIST_MOST))
            wanted += self._files.scroll.winfo_reqwidth()
            wanted = min(wanted, split - sash - self._px(_RIGHT_ROOMY))
        else:
            wanted = self._list_width
        most = split - sash - self._px(_RIGHT_LEAST)
        wide = max(min(wanted, most), self._px(_LIST_LEAST))
        if self._split.sashpos(0) != wide:
            self._split.sashpos(0, wide)
            self.update_idletasks()

    def _fit_card(self, width: int, limit: int, room: int) -> int:
        """Fit the toolbar row and the full card, and return the height that they take.

        *limit* is the height that the full card may take before its notes shrink. *room* is
        the height of the card and the panes together. If the full card leaves the panes too
        little room to show every rung to check, only the toolbar row shows, unless the user
        opened the card at this step.

        At the same step and the same window size, the card keeps its height and the choice.
        So a check's message never moves the panes while the user compares them with CLICK.
        """
        view = self._card_view
        place = self._place()
        size = (place, self._card_wanted, width, self._main.winfo_height(), self._notice)
        if self._card_kept is not None and self._card_kept[0] == size:
            _size, height, squeezed = self._card_kept
            view.set_open(self._card_wanted and not squeezed, squeezed=squeezed)
            return view.fit(width, min(limit, height))
        view.set_open(self._card_wanted)
        needed = view.fit(width, limit)
        squeezed = False
        if (
            self._card_wanted
            and self._card_squeeze_off_at != place
            and room - needed < self._panes.wanted()
        ):
            squeezed = True
            view.set_open(False, squeezed=True)
            needed = view.fit(width, limit)
        self._card_kept = (size, needed, squeezed)
        return needed

    def _on_restore_edits(self) -> None:
        """Put the workspace's edits back from their newest backup."""
        if self._restore_edits is not None:
            self._restore_edits(self)

    def _sync_options(self) -> None:
        """Grey out the Options entries that would change nothing now.

        While a copied step waits for "Next", every entry would change the step that the user
        is pasting, so all of them are grey until "Next". The card says what to do. Restore
        Edits needs the workspace.
        """
        under_way = self._maybe_pasted() or self._adding_subroutine
        state = "disabled" if under_way else "normal"
        for label in (
            f"Copy: {_COPY_CHANGED}",
            f"Copy: {_COPY_WHOLE}",
            _SHOW_NICKNAMES,
            _IGNORE_SPACING,
        ):
            self._options_menu.entryconfigure(label, state=state)
        restorable = self._source_dir is not None and self._restore_edits is not None
        self._options_menu.entryconfigure(
            _RESTORE_EDITS, state="normal" if restorable and not under_way else "disabled"
        )

    def _show_source(self) -> None:
        self._sync_options()
        self.title(self._source.title)
        self._title_lbl.configure(text=self._source.title)
        if self._refresh_source is None:
            self._refresh_btn.grid_forget()
        else:
            label = self._source.label
            if len(label) > _REFRESH_CHARS:
                label = f"{label[:_REFRESH_CHARS]}…"
            self._refresh_btn.configure(text=f"↻ Refresh from {label}")
            self._refresh_btn.grid(row=0, column=4, padx=(10, 0))

    def __init__(
        self,
        parent: tk.Widget,
        folder: Path,
        *,
        get_mdb_path: Callable[[], Path | None],
        get_click_hwnd: Callable[[], int | None],
        get_saved_program: Callable[[], SavedProgram],
        get_project_store: Callable[[], AddressStore | None],
        open_staged_nicknames: Callable[[], None],
        source: ProposalSource,
        source_dir: Path | None = None,
        refresh_source: Callable[[], None] | None = None,
        select: tuple[str, list[int] | None] | None = None,
        on_pasted: Callable[[str], None] | None = None,
        restore_edits: Callable[[tk.Misc], None] | None = None,
        sync_edits: Callable[[], set[int] | None] | None = None,
    ):
        """Open the window on *folder*.

        *source* says where the folder's proposal comes from, which decides what starts
        out taken. *source_dir* is the workspace ``src/plc`` that the folder was just
        exported from. The panes then show that source as written, and the Address
        Editor handles the nicknames. *refresh_source* copies the folder again from where
        it came from, such as another CLICK window's last save. The window shows a button
        that calls it.
        *select* starts on one program, and may name rungs of it to paste. The
        differences that hold those rungs are taken and the others are skipped.
        *on_pasted* is called with a status message when a CLICK save holds everything
        taken and the window closes itself.
        *restore_edits* puts the newest backup of the workspace's ``src/plc`` back and opens
        Review Changes on it. Options offers it while the window shows the workspace.

        For a plain folder, nicknames.csv is staged in the store that *get_project_store*
        returns. That store holds the data of CLICK's database. *get_project_store* returns
        None when there is no such store. *open_staged_nicknames* opens the Address Editor on
        the staged nicknames so that the user can Sync.

        For the workspace, the Tags row shows the edits in that store that are not synced
        yet. *sync_edits* writes them to CLICK's database and returns the keys that it wrote.
        It returns None, and writes nothing, while a cell in the Address Editor is being edited.
        """
        super().__init__(parent)

        self._folder = folder
        self._source_dir = source_dir
        # Where the proposal comes from, which sets what starts out taken
        self._source = source
        self._refresh_source = refresh_source
        self._restore_edits = restore_edits
        self._get_mdb_path = get_mdb_path
        self._get_click_hwnd = get_click_hwnd
        # Returns CLICK's last save of the program as CSVs, in the generated workspace's
        # csv/ folder
        self._get_saved_program = get_saved_program
        self._on_pasted = on_pasted
        self._get_project_store = get_project_store
        self._open_staged_nicknames = open_staged_nicknames
        self._sync_edits = sync_edits
        # How many rows of the store are not synced yet, or None without the Tags row or a store
        self._tags_unsynced: int | None = None
        # The Address Editor's sheet that the Tags row shows, and the store that it shows
        self._tags_panel: AddressPanel | None = None
        self._tags_store: AddressStore | None = None
        # True after a Sync on the Tags row until CLICK saves, so the window waits for the save
        self._tags_synced = False

        # The folder's ladder CSVs as read, by name, and the time they were read
        self._programs: dict[str, ProposedProgram] = {}
        self._read_at = ""
        # The folder's CSV files as they were just before ClickNick read them (_csv_files)
        self._read_files: dict[Path, tuple[int, int]] = {}
        # (display_name, path, rung_count, description)
        self._folder_items: list[tuple[str, Path, int, str]] = []
        # The rows of the list: the folder's items, then programs only in CLICK
        self._items: list[tuple[str, Path, int, str]] = []
        self._done: set[str] = set()
        self._current_idx: int | None = None
        # Whether the current step's new rungs are loaded (_copied), and how
        self._copied_now = False
        # True when ClickNick loaded the rungs as the step opened, not at a click of the user's
        self._opened_copy = False
        # True once CLICK was the foreground window while the step's loaded rungs were on the
        # clipboard (_watch_step)
        self._seen_in_click = False
        # The clipboard's change count just after the step's rungs went on it, or None
        self._copy_seq: int | None = None
        # The _place of the step that ClickNick last loaded, or tried to load, as it opened
        self._opened_at: tuple[object, ...] | None = None
        # Whether the card last showed the loaded rungs as still on the clipboard
        self._held_shown: bool | None = None
        # The timer of _watch_step, or ""
        self._step_timer = ""
        self._copied = False
        # The Copy switch's setting that the current step is shown under
        self._copy_whole_shown = _read_copy_whole()
        # What just happened, such as why a copy failed. The card shows it until the step changes.
        self._message = ""
        # The notice under the header (_update_notice), and whether a click opened it in full
        self._notice = ""
        self._notice_open = False
        # The width that the user dragged the list to, or None to fit the files
        self._list_width: int | None = None
        self._fit_timer = LayoutTimer(self, self._fit)
        # Draws the panes again once the nicknames in CLICK's data change (_on_names_changed)
        self._names_timer = LayoutTimer(self, self._redraw_nicknames)
        # Watches for a copy in CLICK while the card asks the user to check with Ctrl+C
        self._copy_watch = CopyWatch(self, self._on_click_copy)
        # Shows the step on CLICK's ladder grid at each step that the user does in CLICK
        self._click_strip = ClickStrip(self, get_click_hwnd, on_press=self._on_strip_press)
        # With two Review Changes windows open, the strip of the one that the user works in shows
        self.bind("<FocusIn>", lambda _event: self._click_strip.claim(), add="+")
        # The _place of the step whose check matched the user's copy, or None
        self._matched_at: tuple[object, ...] | None = None
        # The _place of the step whose copied rungs the user's copy in CLICK then replaced on
        # the clipboard, or None. Only that step's card says so.
        self._replaced_at: tuple[object, ...] | None = None
        # How many message boxes are open (_ask)
        self._questions = 0
        # True if the user copied CLICK's rungs while a box was open. Nothing checked them.
        self._copy_dropped = False
        # The last check of a copy in CLICK: the step's _place, the mark, the short words for
        # the toolbar row and the whole message. None before the first check.
        self._checked: tuple[tuple[object, ...] | None, CheckMark, str, str] | None = None
        preferences = _read_preferences()
        # Whether the user chose to show the full card (Steps ▴), or None if they never chose
        choice = preferences.get("full_card")
        self._card_choice: bool | None = choice if isinstance(choice, bool) else None
        # Whether the full card shows for the current card (_card_open)
        self._card_wanted = False
        # The _place where the user closed the full card, so a note there does not open it
        self._card_closed_at: tuple[object, ...] | None = None
        # The _place where the user opened the full card with "N notes", for that step only
        self._card_opened_at: tuple[object, ...] | None = None
        # The _place where the user opened the full card, so a low window does not close it
        self._card_squeeze_off_at: tuple[object, ...] | None = None
        # What the last fit of the card was for, its height, and whether the window was too
        # low for the full card. The same step at the same size keeps them, so the panes do
        # not move when a check's message comes.
        self._card_kept: tuple[tuple[object, ...], int, bool] | None = None
        self._watch = ""  # The timer of _watch_saved_program
        self._tips = ""  # The timer of _show_first_time_tips
        # Program name -> the rung numbers asked for. After the comparison, the differences
        # that hold those rungs are taken and the others are skipped.
        self._selection: dict[str, list[int]] = {}
        # These are per program and for this window only. Skipped differences stay as CLICK
        # has them. Pasted ones are in CLICK but not saved yet.
        self._skipped: dict[str, frozenset[DifferenceKey]] = {}
        self._pasted: dict[str, frozenset[DifferenceKey]] = {}
        # Programs that CLICK holds, or may hold, unsaved pastes of, where ClickNick cannot match
        # the pastes to the current comparison. Either a new reading of the folder changed the
        # program (_carry_pasted), or a copied step changed and may be pasted (_note_unplaced),
        # or ClickNick cannot read all of CLICK's copy (_record_whole_paste). ClickNick copies
        # these programs whole until CLICK saves.
        self._unplaced: set[str] = set()
        # Programs to step through even though they have many steps (_copied_whole_for_steps)
        self._step_through: set[str] = set()
        # Programs only in CLICK whose keep-or-delete choice is the opposite of the source's
        # default (ProposalSource.deletes_only_in_click, see _kept)
        self._flipped_in_click: set[str] = set()
        # The comparison that the skips and pastes were made on, to carry them over
        self._basis: dict[str, ProgramChange] = {}
        # Programs whose difference has been shown
        self._viewed: set[str] = set()
        self._nickname_path: Path | None = None
        # The folder's nicknames.csv as read (None when there is none, or it is
        # unreadable), whether they are skipped, and how they differ (_refresh_nicknames)
        self._nickname_rows: dict[int, AddressRow] | None = None
        self._nickname_error = ""
        # The fields that nicknames.csv has a column for. Staging leaves the other fields as
        # they are.
        self._nickname_fields: frozenset[str] = frozenset()
        self._nicknames_skipped = not self._source.takes_nicknames
        self._nickname_plans: tuple[NicknamePlan, NicknamePlan] | None = None
        # Program name -> how the program differs from CLICK. A name is missing when
        # ClickNick does not know, for example with no workspace or an unreadable CSV.
        self._changes: dict[str, ProgramChange] = {}
        # Programs that CLICK has and the folder lacks. Each change shows all of the
        # program's rungs as removed.
        # The unchanged rungs that the user asked to see, and what the panes showed when they did
        self._extra: Extra = {}
        self._extra_change: ProgramChange | None = None
        self._extra_shown: tuple[object, ...] = ()
        self._only_in_click: dict[str, ProgramChange] = {}
        # Folder items that CLICK's last save lacks. A subroutine among them must be created
        # in CLICK first.
        self._missing_in_click: frozenset[str] = frozenset()
        # CLICK's rungs whose comment program_save left out, by folder program. A folder
        # without main.csv has no comparison, so the window reads them from here.
        self._click_unread: dict[str, tuple[int | None, ...]] = {}
        self._click_compared = False
        self._adding_subroutine = False
        self._compare_note = ""
        # The row whose difference the panes show (the current step, or a row clicked
        # to read), and which of its differences is being looked at
        self._view_name: str | None = None
        self._view_block = 0
        # pyrung source of CLICK's program and the folder's, generated when first shown
        self._before_sources: BundleSources | None = None
        self._after_sources: BundleSources | None = None
        # The nickname of each address in CLICK's database, and the nicknames that the
        # workspace's Tags leave there (_nicknames, _after_nicknames). The window reads them
        # when the panes first show rungs. The window observes the store that they come from.
        self._click_nicknames: dict[str, str] | None = None
        self._tags_nicknames: dict[str, str] | None = None
        self._names_store: AddressStore | None = None
        self._saved_program = SavedProgram()
        # CLICK's save count as last seen (SavedProgram.save_count). A different count means
        # that CLICK saved.
        self._save_count: int | None = None
        # True when CLICK has saved since programs were marked done. The next comparison
        # checks them.
        self._done_unchecked = False

        self._create_widgets()
        most_wide, most_high = _most_size(parent)
        least = (min(self._least_wide(), most_wide), min(self._px(_LEAST_HIGH), most_high))
        self.minsize(*least)
        self.geometry(_open_geometry(parent, least))
        self._show_source()
        self.reload(source, source_dir=source_dir, refresh_source=refresh_source, select=select)
        # The session of the project being pasted into. It is kept through a brief
        # disconnect.
        self._project_session = self._saved_program.session
        self._watch = self.after(_WATCH_INTERVAL_MS, self._watch_saved_program)
        # A box that opened from an idle callback could open inside a layout (LayoutTimer)
        self._tips = self.after(1, self._show_first_time_tips)

    def reload(
        self,
        source: ProposalSource,
        *,
        source_dir: Path | None = None,
        refresh_source: Callable[[], None] | None = None,
        select: tuple[str, list[int] | None] | None = None,
    ) -> None:
        """Read the folder again after it was exported, opened or copied again.

        The arguments are the same as for the constructor. Programs already marked done
        stay done unless their rungs changed. What was pasted stays pasted if ClickNick can
        match it to the new reading (_carry_pasted). A step that was copied stays current if
        the new reading still has it (_keep_copy). Skipped differences stay skipped.
        Rungs asked for by number replace the program's choices. If the source is a
        different one (the workspace's export, or the folder itself), the nicknames and the
        programs only in CLICK start over from the new source's defaults. Skips and what
        was pasted stay, because they are about what CLICK holds.
        """
        copied = self._work() if self._maybe_pasted() else None
        self._source_dir = source_dir
        if refresh_source is not self._refresh_source:
            self._refresh_source = refresh_source
            self._show_source()
        if source != self._source:
            # A deletion marked done stays a deletion under the new default
            deleted = {
                name for name in self._done if name in self._only_in_click and not self._kept(name)
            }
            self._source = source
            self._flipped_in_click = set() if source.deletes_only_in_click else deleted
            self._nicknames_skipped = not source.takes_nicknames
            self._show_source()
        self._selection = {select[0]: select[1]} if select and select[1] else {}
        if self._selection:
            # Rungs were asked for by number. This is not the user's choice, so it is not saved.
            self._copy_whole_var.set(False)
            self._copy_whole_shown = False
        self._start(select[0] if select else None, keep_done=True, copied=copied)

    @property
    def shows_workspace_proposal(self) -> bool:
        """Return whether the folder is the export of the workspace's own source."""
        return self._source_dir is not None

    def show(self) -> None:
        """Bring the window to the front. A new Toplevel may not be mapped yet, so deiconify it."""
        self.deiconify()
        self.lift()
        self.focus_force()
