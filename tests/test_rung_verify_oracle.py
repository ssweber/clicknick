"""Random tests that ``rung verify`` never counts a rung that CLICK does not have.

Each case makes random programs, stages a random export, and then pastes some of it and edits
CLICK by hand. ``_staged_rungs_in_click`` works out the right count by counting copies. It does
not align the programs, so it shares no code with the check.
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from laddercodec import Coil, Rung, write_csv

from clicknick.ladder.program import (
    LegacyEncoding,
    UnreadComment,
    write_legacy_encodings,
    write_unread_comments,
)
from clicknick.services.rung_diff import ProposedProgram, compare_bundle, compare_rungs
from clicknick.services.rung_verify import StagedExport, check_staged

_CASES = 300
# A program is a list of coil numbers. There are few coils, so rungs repeat often.
_COILS = 5
_PROGRAMS = ("main.csv", "subroutines/Fill.csv", "subroutines/Rinse.csv")


def _rungs(coils: list[int]) -> list[Rung]:
    return [
        Rung(conditions=[["-"] * 31], instructions=[Coil(f"Y{coil:03}")], comment=None)
        for coil in coils
    ]


def _write(root: Path, programs: dict[str, list[int]]) -> None:
    for name, coils in programs.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        write_csv(path, _rungs(coils), index=True)


@dataclass
class _Case:
    # CLICK's programs at rung apply
    before: dict[str, list[int]] = field(default_factory=dict)
    export: dict[str, list[int]] = field(default_factory=dict)
    # CLICK's programs at rung verify
    now: dict[str, list[int]] = field(default_factory=dict)


def _mutate(rng: random.Random, coils: list[int], edits: int) -> list[int]:
    """Return *coils* after random inserts, deletes, moves, copies and replacements."""
    coils = list(coils)
    for _ in range(edits):
        at = rng.randrange(len(coils) + 1)
        action = rng.choice(["insert", "delete", "move", "copy", "replace"])
        if action == "insert" or not coils:
            coils.insert(at, rng.randint(1, _COILS))
        elif action == "delete":
            del coils[at % len(coils)]
        elif action == "move":
            coil = coils.pop(at % len(coils))
            coils.insert(rng.randrange(len(coils) + 1), coil)
        elif action == "copy":
            coils.insert(at, rng.choice(coils))
        else:
            coils[at % len(coils)] = rng.randint(1, _COILS)
    return coils


def _paste(rng: random.Random, before: list[int], export: list[int]) -> list[int]:
    """Return CLICK's rungs after the user pasted some of the differences."""
    result: list[int] = []
    for tag, i1, i2, j1, j2 in compare_rungs(_rungs(before), _rungs(export)).opcodes:
        pasted = tag != "equal" and rng.random() < 0.6
        result.extend(export[j1:j2] if pasted else before[i1:i2])
    return result


def _make_case(rng: random.Random) -> _Case:
    case = _Case()
    for name in _PROGRAMS:
        before = [rng.randint(1, _COILS) for _ in range(rng.randrange(7))]
        export = _mutate(rng, before, rng.randrange(5))
        now = rng.choice([export, _paste(rng, before, export)])
        if rng.random() < 0.6:
            now = _mutate(rng, now, rng.randrange(4))
        for side, coils in ((case.before, before), (case.export, export), (case.now, now)):
            # A subroutine can be missing on any side
            if name == "main.csv" or rng.random() < 0.8:
                side[name] = coils
    return case


def _stage(case: _Case, folder: Path) -> StagedExport:
    _write(folder / "before", case.before)
    programs = [
        ProposedProgram(name, folder / "csv_output" / name, tuple(_rungs(coils)), len(coils))
        for name, coils in case.export.items()
    ]
    return StagedExport.of(
        programs,
        compare_bundle(programs, folder / "before", ignore_spacing=True),
        save_count=0,
        staged_at=datetime(2026, 1, 2, 14, 5),
    )


def _put_in_doubt(rng: random.Random, csv_dir: Path, case: _Case) -> bool:
    """Make ClickNick unable to read a rung or a comment in *csv_dir*.

    Take the rung out of ``case.now``, because it must not count, and return True. An unread
    comment in a program that rung apply did not change does not matter. Then return False.
    """
    name = rng.choice(sorted(case.now))
    coils = case.now[name]
    rung = rng.choice([None, *range(1, len(coils) + 1)])
    if rng.random() < 0.5:
        item = LegacyEncoding(name, "", rung, "", "", "", unreadable=True)
        write_legacy_encodings(csv_dir, [item])
    else:
        write_unread_comments(csv_dir, [UnreadComment(name, "", rung)])
        if name in case.before and case.before[name] == case.export.get(name):
            return False
    case.now[name] = [] if rung is None else coils[: rung - 1] + coils[rung:]
    return True


def _staged_rungs_in_click(case: _Case, staged: dict[str, list[int]]) -> int:
    """Return how many *staged* rungs CLICK has, by counting the copies of each rung.

    CLICK's copies go to the unstaged rungs of the export first. So a staged rung counts only
    if CLICK has a copy left over.
    """
    total = 0
    for name, coils in staged.items():
        export, now = Counter(case.export[name]), Counter(case.now.get(name, []))
        for coil, copies in Counter(coils).items():
            unstaged = export[coil] - copies
            total += min(copies, max(0, now[coil] - unstaged))
    return total


def test_verify_never_counts_a_rung_that_click_lacks(tmp_path: Path) -> None:
    counted = passed = 0
    for seed in range(_CASES):
        rng = random.Random(seed)
        case = _make_case(rng)
        folder = tmp_path / str(seed)
        staged = _stage(case, folder)
        rungs = {
            name: [case.export[name][number - 1] for number in numbers]
            for name, numbers in staged.changed.items()
        }
        _write(folder / "now", case.now)
        doubt = rng.random() < 0.3 and _put_in_doubt(rng, folder / "now", case)
        result = check_staged(staged, folder / "now")

        assert result.staged == sum(map(len, rungs.values())), seed
        assert 0 <= result.present <= _staged_rungs_in_click(case, rungs), seed
        same = all(case.now.get(name) == coils for name, coils in case.export.items())
        if result.ok:
            assert same, seed
            assert result.present == result.staged, seed
        elif not doubt:
            assert not same, seed
        counted += result.present
        passed += result.ok
    # The cases must reach both a count above zero and an exact match
    assert counted > _CASES / 10
    assert passed > _CASES / 20


def test_verify_counts_every_staged_rung_after_a_full_paste(tmp_path: Path) -> None:
    for seed in range(60):
        case = _make_case(random.Random(seed))
        folder = tmp_path / str(seed)
        staged = _stage(case, folder)
        _write(folder / "now", case.export)
        result = check_staged(staged, folder / "now")
        assert result.ok, seed
        assert result.present == result.staged, seed
