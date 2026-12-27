"""Match pyrung's answer to ``why <tag>`` to the CLICK rungs that it talks about.

pyrung answers a ``why`` line with one entry for each rung, or branch of a rung, that explains
the tag. An entry names its tags and contacts, but it does not know CLICK's ladder grid. This
module reads the ladder CSVs that the simulated program was generated from (``read_ladder``).
It then finds each entry's CLICK rung, and the grid cell of each contact (``explain``). The
result is what ``ladder/drawing.py`` needs to draw the rung with its live values.

An entry belongs to the rung whose ``# Rn`` marker is on the entry's source line. pyrung's own
``rung_index`` counts a For loop as one rung, and CLICK counts the For, each rung of its body
and the Next.

This module never guesses. When two places could hold different values, the cell gets no state.
When the rung is unknown, the answer keeps pyrung's text for it.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from laddercodec import Call, CompareContact, Contact, ForLoop, Next, Rung, Tee, read_csv
from pyclickplc.addresses import normalize_address

from ..ladder.boxes import Field, Info, box_spec
from ..ladder.drawing import CellLive, RungLive, is_address, is_box
from .project_workspace import plc_source_dir, plc_source_is_modified
from .rung_diff import BundleSources, click_nicknames

_MARKER = re.compile(r"#\s*R(\d+)\s*$")
#: The fields of a laddercodec instruction that hold an address that the instruction writes.
_WRITTEN_FIELDS = (
    "operand", "range_end", "done", "accumulator", "dest", "dest_start", "dest_end", "result",
    "found", "start_bit", "end_bit", "outputs", "current_step", "completion_flag", "on_acc",
    "off_acc", "receiving", "sending", "success", "error", "exception_response",
)  # fmt: skip


@dataclass(frozen=True)
class _Span:
    """The source lines of one CLICK rung."""

    first: int
    last: int
    number: int


@dataclass(frozen=True)
class LadderProgram:
    """The rungs of one program, and the source lines that tie pyrung's entries to them."""

    rungs: tuple[Rung, ...]
    spans: tuple[_Span, ...]

    def number_at(self, line: int | None) -> int | None:
        """Return the CLICK rung number of source *line*, or None if no rung holds it."""
        holding = [] if line is None else [s for s in self.spans if s.first <= line <= s.last]
        # A rung in a For loop lies inside the For's own lines. The shortest span is the rung's.
        best = min(holding, key=lambda s: s.last - s.first, default=None)
        return None if best is None or best.number > len(self.rungs) else best.number


@dataclass(frozen=True)
class Ladder:
    """CLICK's rungs for the program that the simulation runs."""

    #: Subroutine name, casefolded, or "" for the main program
    programs: Mapping[str, LadderProgram]
    nicknames: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class WhyRung:
    """One rung of an answer. *rung* is None when ClickNick cannot tell which CLICK rung it is."""

    title: str
    rung: Rung | None = None
    live: RungLive | None = None
    #: pyrung's text: for an entry with no rung, or for what the drawing cannot show
    lines: tuple[str, ...] = ()
    #: True for a rung that explains the value by itself. The other rungs lead to these.
    direct: bool = True


@dataclass(frozen=True)
class WhyAnswer:
    """The answer to why an address has its value."""

    address: str
    nickname: str
    value: str
    scan: int | None
    #: Sentences about the answer as a whole, such as a force on one of its addresses
    notes: tuple[str, ...]
    rungs: tuple[WhyRung, ...]
    nicknames: Mapping[str, str] = field(default_factory=dict)
    #: The earlier scan that set the value, or None if *scan* set it or pyrung does not know
    since: int | None = None
    #: What the session knows about the run that *scan* belongs to. Only the session reads it.
    moment: object = None


# ---------------------------------------------------------------- the ladder


def _with_name(statement: ast.stmt) -> str:
    """Return the name of the function that a ``with`` statement calls, or ""."""
    if not isinstance(statement, ast.With):
        return ""
    call = statement.items[0].context_expr
    if not isinstance(call, ast.Call):
        return ""
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return call.func.id if isinstance(call.func, ast.Name) else ""


def _is_comment(statement: ast.stmt) -> bool:
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Call)
        and isinstance(statement.value.func, ast.Name)
        and statement.value.func.id == "comment"
    )


def _loop_spans(statement: ast.With, number: int, rungs: Sequence[Rung]) -> list[_Span]:
    """Return the spans of the rungs in the For loop that rung *number* starts.

    The generator writes no ``# Rn`` marker inside a loop. Each statement of the loop's body is
    one CLICK rung, from the one after the For to the one before the Next. If the CSV has no
    Next there, the body does not line up with CLICK's rungs, and no span is returned.
    """
    loop = next((s for s in statement.body if _with_name(s) == "forloop"), None)
    if not isinstance(loop, ast.With):
        return []
    body = [s for s in loop.body if not _is_comment(s)]
    after = number + len(body)
    if after >= len(rungs) or not isinstance(rungs[after].instructions[0], Next):
        return []
    return [
        _Span(s.lineno, s.end_lineno or s.lineno, number + i) for i, s in enumerate(body, start=1)
    ]


def rung_spans(source: str, rungs: Sequence[Rung]) -> tuple[_Span, ...]:
    """Return the source lines of each CLICK rung in *source*, a generated pyrung file."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ()
    lines = source.splitlines()
    spans: list[_Span] = []

    def visit(body: Iterable[ast.stmt]) -> None:
        number: int | None = None
        for statement in body:
            name = _with_name(statement)
            if isinstance(statement, ast.With) and name in ("rung", "continued"):
                if name == "rung":
                    # The marker is on the last line of the with statement's own header.
                    header = lines[statement.lineno - 1 : statement.body[0].lineno]
                    found = [m for m in map(_MARKER.search, header) if m]
                    number = int(found[0].group(1)) if found else None
                if number is None:
                    continue
                last = statement.end_lineno or statement.lineno
                spans.append(_Span(statement.lineno, last, number))
                if number <= len(rungs) and isinstance(rungs[number - 1].instructions[0], ForLoop):
                    spans.extend(_loop_spans(statement, number, rungs))
            elif not _is_comment(statement):
                visit(getattr(statement, "body", ()))

    visit(tree.body)
    return tuple(spans)


def read_ladder(project_dir: Path) -> Ladder | None:
    """Read CLICK's rungs from the workspace in *project_dir*.

    Return None if ``src/plc`` was edited. The CSVs then hold another program. A program whose
    CSV cannot be read is left out.
    """
    if plc_source_is_modified(project_dir):
        return None
    csv_dir = project_dir / "csv"
    # No manifest is read here. The markers number the rungs of source that nobody edited.
    sources = BundleSources.workspace(plc_source_dir(project_dir), csv_dir)
    programs: dict[str, LadderProgram] = {}
    for path in (csv_dir / "main.csv", *sorted((csv_dir / "subroutines").glob("*.csv"))):
        main = path.parent == csv_dir
        source = sources.text("main.csv" if main else f"subroutines/{path.name}")
        try:
            rungs = tuple(read_csv(path))
        except Exception:
            continue
        programs["" if main else path.stem.casefold()] = LadderProgram(
            rungs, rung_spans(source, rungs)
        )
    return Ladder(programs, click_nicknames(csv_dir)) if programs else None


# ---------------------------------------------------------------- contacts and cells


def _constant(text: str) -> object:
    """Return a constant so that pyrung's and CLICK's ways to write it compare equal."""
    text = text.strip()
    if len(text) >= 2 and text[0] in "'\"" and text[-1] == text[0]:
        return text[1:-1]
    if re.fullmatch(r"[0-9A-Fa-f]+h", text):
        return float(int(text[:-1], 16))
    try:
        return float(text)
    except ValueError:
        return text


def _token_key(token: Contact | CompareContact) -> tuple:
    if isinstance(token, Contact):
        return token.kind, normalize_address(token.operand) or token.operand
    sides = (token.left, token.right)
    return ("compare", token.op, *(normalize_address(s) or _constant(s) for s in sides))


def _entry_key(contact: Mapping[str, Any], to_address: Callable[[str], str]) -> tuple:
    tags = [to_address(tag) for tag in contact["tags"]]
    if contact["kind"] != "compare":
        return contact["kind"], tags[0] if tags else ""
    operands = list(contact["operands"])
    if len(tags) == len(operands):
        return ("compare", contact["operator"], *tags)
    # One side is a constant. pyrung names each tag side by a text that is not its tag name,
    # such as Timer1.Acc for Timer1_Acc, so the constant is the side that reads as one.
    sides: list[object] = []
    for text in operands:
        value = _constant(text)
        is_constant = isinstance(value, float) or text[:1] in ("'", '"')
        sides.append(value if is_constant or not tags else tags.pop(0))
    return ("compare", contact["operator"], *sides)


def show_value(address: str, value: object) -> str:
    """Return *value* as CLICK shows a value of *address*."""
    if isinstance(value, bool):
        return "ON" if value else "OFF"
    if value is None:
        return "?"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, int) and address.startswith(("DH", "XD", "YD")):
        return f"{value:X}h"
    return f'"{value}"' if isinstance(value, str) else str(value)


def output_rows(rung: Rung) -> dict[tuple[int, int], frozenset[int]]:
    """Return, for each contact's cell ``(row, column)``, the rows of the outputs that it feeds.

    Power leaves a contact on its right. It runs right along a row, and up or down a wire.
    """
    grid = rung.conditions
    rows, columns = len(grid), max((len(row) for row in grid), default=0)

    def cell(r: int, c: int) -> object:
        return grid[r][c] if 0 <= r < rows and c < len(grid[r]) else ""

    def goes_down(r: int, c: int) -> bool:
        token = cell(r, c)
        return r + 1 < rows and (token in ("T", "|") or isinstance(token, Tee))

    def reach(r: int, c: int) -> frozenset[int]:
        found: set[int] = set()
        seen: set[tuple[int, int]] = set()
        todo = [(r, c)]
        while todo:
            at = todo.pop()
            if at in seen:
                continue
            seen.add(at)
            row, column = at
            if column >= columns:
                found.add(row)
                continue
            if goes_down(row, column):
                todo.append((row + 1, column))
            if row and goes_down(row - 1, column):
                todo.append((row - 1, column))
            if cell(row, column) not in ("", "|"):
                todo.append((row, column + 1))
        return frozenset(found)

    return {
        (r, c): reach(r, c + 1)
        for r in range(rows)
        for c in range(len(grid[r]))
        if not isinstance(cell(r, c), str)
    }


def _written(token: object) -> set[str]:
    """Return the addresses that the fields of an instruction name as written."""
    found: set[str] = set()
    for name in _WRITTEN_FIELDS:
        value = getattr(token, name, None)
        for text in value if isinstance(value, tuple) else (value,):
            if isinstance(text, str) and is_address(text):
                found.add(normalize_address(text) or text)
    return found


def _rows_of(entry: Mapping[str, Any], rung: Rung, writes: set[str]) -> set[int]:
    """Return the rows of the instructions that *entry*, one branch of *rung*, runs."""
    tokens = {r: t for r, t in enumerate(rung.instructions) if not isinstance(t, str)}
    if len(tokens) == 1:
        return set(tokens)
    texts = " ".join(entry["instructions"])
    return {
        r
        for r, token in tokens.items()
        if _written(token) & writes
        or (isinstance(token, Call) and f'"{token.subroutine}"' in texts)
    }


def _agreed(states: list) -> Any:
    """Return the one state that every item of *states* has, or None."""
    return states[0] if states and all(s == states[0] for s in states) else None


def rung_live(
    rung: Rung, entries: Iterable[Mapping[str, Any]], to_address: Callable[[str], str]
) -> RungLive:
    """Return the live state of *rung* from its *entries*, one for each branch in the answer.

    One rung can hold the same contact twice, and the two can differ when a branch changes the
    tag in between. So a contact takes its state only from an entry whose output it feeds. A
    contact that feeds no output of the answer gets no state.
    """
    #: Each output or pin row, with the contacts that pyrung reported for it
    contacts: dict[int, list[Mapping[str, Any]]] = {}
    power: dict[int, list[bool | None]] = {}
    read: dict[int, dict[str, str]] = {}
    for entry in entries:
        writes = {to_address(tag) for tag in entry["writes"]}
        for row in _rows_of(entry, rung, writes):
            token = rung.instructions[row]
            # A Count Down has its main input one row below the top of its box.
            lead = getattr(token, "lead_rows", 0)
            contacts.setdefault(row + lead, []).extend(entry["contacts"])
            power.setdefault(row, []).append(entry["powered"] if entry["ran"] else None)
            values = read.setdefault(row, {})
            for each in entry["reads"]:
                address = to_address(each["tag"])
                if each["known"]:
                    values[address] = show_value(address, each["value"])
            pin_names = token.pin_names() if hasattr(token, "pin_rows") else ()
            pin_rows = getattr(token, "pin_rows", ())[lead:]
            for name, offset in zip(pin_names, pin_rows, strict=False):
                pin = entry["pins"].get(name.strip("."))
                if pin is not None:
                    contacts.setdefault(row + offset, []).extend(pin["contacts"])

    cells: dict[tuple[int, int], CellLive] = {}
    for (r, c), rows in output_rows(rung).items():
        token = rung.conditions[r][c]
        token = token.contact if isinstance(token, Tee) else token
        if not isinstance(token, Contact | CompareContact):
            continue
        key = _token_key(token)
        found = [
            each
            for row in rows
            for each in contacts.get(row, ())
            if _entry_key(each, to_address) == key
        ]
        if not found:
            continue
        values: dict[str, str] = {}
        if isinstance(token, CompareContact):
            read_here = _agreed([each["values"] for each in found])
            for tag, value in zip(found[0]["tags"], read_here or (), strict=False):
                address = to_address(tag)
                values[address] = show_value(address, value)
        cells[(r, c)] = CellLive(_agreed([each["on"] for each in found]), values)
    return RungLive(
        cells=cells,
        rows={row: _agreed(states) for row, states in power.items()},
        values=read,
    )


def _unseen(rung: Rung, live: RungLive) -> tuple[str, ...]:
    """Return a line with the values that the drawing of *rung* has no place for.

    A Math formula and a pointer such as ``DS[DS1]`` draw as text, with no value beside each
    address.
    """
    hidden: dict[str, str] = {}
    for row, values in live.values.items():
        token = rung.instructions[row]
        shown: set[str] = set()
        if is_box(token):
            for line in box_spec(token).lines(token):
                if isinstance(line, Field):
                    shown.update(line.values)
                elif isinstance(line, Info) and line.badge:
                    shown.add(line.text)
        hidden.update((a, v) for a, v in values.items() if a not in shown)
    text = ", ".join(f"{address} = {value}" for address, value in hidden.items())
    return (f"Read {text}",) if text else ()


# ---------------------------------------------------------------- the answer


#: An input of the PLC, or the word that holds a slot's inputs
_INPUT = re.compile(r"XD?\d")


def _notes(
    address: str, why: Mapping[str, Any], name: Callable[[str], str], *, undrawn: bool
) -> tuple[str, ...]:
    """Return the sentences about the whole answer about *address*.

    *name* returns a tag as the user knows it.
    """

    def named(values: Mapping[str, Any]) -> list[str]:
        return [f"{name(tag)} is forced {show_value('', value)}" for tag, value in values.items()]

    notes = []
    if why["stopped"] and not why["effect"]["scan"]:
        notes.append("The PLC is in STOP, and no scan has run yet.")
    elif why["stopped"]:
        notes.append("The PLC is in STOP. These are the rungs of the last scan.")
    if not why["ran"]:
        notes.append(
            "The simulation cannot repeat this scan, so the rungs show the values after it."
        )
    if undrawn:
        notes.append(
            "ClickNick cannot draw these rungs. The workspace no longer holds the program that "
            "the simulation runs, or src/plc was edited."
        )
    notes += [f"{text}. A rung cannot change it." for text in named(why["forced"])]
    notes += [f"{text} from the next scan." for text in named(why["force_pending"])]
    if why["changing"]:
        tags = ", ".join(name(tag) for tag in why["changing"])
        notes.append(f"The next scan changes {tags}.")
    if not why["rungs"]:
        notes.append(
            f"{address} is an input, and no rung writes it. The trace ends here."
            if _INPUT.match(address)
            else "No rung writes this address."
        )
    return tuple(notes)


def _since(effect: Mapping[str, Any]) -> int | None:
    """Return the scan before the one of the answer that set the asked value, or None.

    pyrung names scan 0 if its history does not hold the change, such as for a value that the
    simulation started with.
    """
    since = (effect.get("crumb") or {}).get("scan")
    return since if since and effect["scan"] and since < effect["scan"] else None


def _direct(why: Mapping[str, Any]) -> list[bool]:
    """Return, for each entry of *why*, whether it explains the value of the asked tag by itself.

    Such an entry writes the tag. If the scan did not reach it, then the rungs that call its
    subroutine, and the early returns in that subroutine, say why. They count too.
    """
    entries, tag = why["rungs"], why["effect"]["tag"]
    direct = [tag in entry["leads_to"] for entry in entries]
    if not any(direct):
        # Hide no rung if the answer does not say which one writes the tag.
        return [True] * len(entries)
    #: The programs with an entry that the scan did not reach
    missed: set[str | None] = set()
    todo = [entry for entry, found in zip(entries, direct, strict=True) if found]
    while todo:
        entry = todo.pop()
        program = entry["subroutine"]
        if entry["ran"] or program in missed:
            continue
        missed.add(program)
        for at, other in enumerate(entries):
            returns = "a return" in other["leads_to"] and other["subroutine"] == program
            calls = "a call" in other["leads_to"] and any(
                f'call("{program}")' in text for text in other["instructions"]
            )
            if (returns or calls) and not direct[at]:
                direct[at] = True
                todo.append(other)
    return direct


def _title(entry: Mapping[str, Any], number: int | None) -> str:
    program = entry["subroutine"] or "Main Program"
    title = f"{program}, rung {number}" if number else str(program)
    if entry["run"] > 1:
        title += f" (call {entry['run']} in the scan)"
    return title if entry["ran"] else f"{title}: the scan did not reach this rung"


def explain(
    address: str,
    why: Mapping[str, Any],
    ladder: Ladder | None,
    to_address: Callable[[str], str],
) -> WhyAnswer:
    """Return the answer about *address* from the ``why`` field of pyrung's answer.

    *to_address* returns the CLICK address of a tag of the simulated program. Without a
    *ladder*, each rung holds only pyrung's text.
    """
    nicknames = ladder.nicknames if ladder is not None else {}

    def name(tag: str) -> str:
        found = to_address(tag)
        return f"{found} {nicknames.get(found, '')}".strip()

    # The entries of one rung, in the order that pyrung gives them, nearest first
    groups: dict[tuple, tuple[int | None, LadderProgram | None, list[Mapping[str, Any]]]] = {}
    direct: set[tuple] = set()
    explains = _direct(why)
    for index, entry in enumerate(why["rungs"]):
        program = (
            None if ladder is None else ladder.programs.get((entry["subroutine"] or "").casefold())
        )
        number = None if program is None else program.number_at(entry["source_line"])
        key = (entry["subroutine"], number, entry["run"]) if number else (index,)
        groups.setdefault(key, (number, program, []))[2].append(entry)
        if explains[index]:
            direct.add(key)

    rungs = []
    for key, (number, program, entries) in groups.items():
        near = key in direct
        title = _title(entries[0], number)
        if program is None or number is None:
            rungs.append(WhyRung(title, lines=tuple(entries[0]["lines"]), direct=near))
            continue
        rung = program.rungs[number - 1]
        live = rung_live(rung, entries, to_address)
        rungs.append(WhyRung(title, rung, live, _unseen(rung, live), near))
    effect = why["effect"]
    return WhyAnswer(
        address=address,
        nickname=nicknames.get(address, ""),
        value=show_value(address, effect["to"]),
        scan=effect["scan"],
        notes=_notes(address, why, name, undrawn=ladder is None and bool(why["rungs"])),
        rungs=tuple(rungs),
        nicknames=nicknames,
        since=_since(effect),
    )
