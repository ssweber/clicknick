"""Rung commands for live editing.

Program listing, preview, and reverse-path (pyrung -> ladder) operations.
Reads from the active project workspace published by AnalysisService.
"""

from __future__ import annotations

import ast
import re
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..connection_session import ConnectionSession
    from ..services.rung_diff import BundleComparison, ProgramChange, ProposedProgram
    from ..services.rung_verify import NumberedRung, StagedCheck
    from .dispatch import DispatchContext

from ..services.project_workspace import (
    NO_WINDOW,
    WorkspaceBusyError,
    exported_plc_source_set_aside,
    headless_python,
    plc_source_dir,
    plc_source_fingerprint,
    plc_source_is_exported,
    plc_source_is_modified,
    project_environment,
    record_exported_plc_source,
)
from ..services.rung_diff import BundleSources, comment_summary, rung_start_lines

_SUBROUTINE_NAME_RE = re.compile(r'@subroutine\("([^"]+)"\)')

# The reply when the only differences are in comment spacing
_SPACING_NOTE = (
    "NOTE: Some comments differ from CLICK's only in spacing. To see them, untick "
    "Ignore comment spacing in Review Changes."
)


def _now() -> datetime:
    """Return the local time. Tests replace this function."""
    return datetime.now()


def _get_csv_stem(project_dir: Path, stem: str) -> str:
    """Map a Python file stem to the subroutine display name used in CSV filenames."""
    if stem == "main":
        return "main"
    path = plc_source_dir(project_dir) / "subroutines" / f"{stem}.py"
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return stem
    m = _SUBROUTINE_NAME_RE.search(source)
    return m.group(1) if m else stem


def _get_project_dir(ctx: DispatchContext) -> Path:
    """Get the active project workspace, or raise."""
    from ..connection_session import no_workspace_reason

    analysis = ctx.analysis
    project_dir = analysis.project_dir if analysis is not None else None
    status = getattr(getattr(analysis, "status", None), "value", None)
    if status == "building":
        raise WorkspaceBusyError(project_dir or "the workspace")
    if project_dir is None or not project_dir.is_dir():
        if status == "failed":
            error = getattr(analysis, "error", None)
            if error:
                raise ValueError(f"Could not build the workspace: {error}")
            raise ValueError("Could not build the workspace.")
        if project_dir is not None:
            # A build finished, and then the folder was deleted or moved.
            raise ValueError(
                f"The workspace folder {project_dir} is gone. Use Workspace > Reload from CLICK."
            )
        raise ValueError(f"There is no workspace. {no_workspace_reason(ctx.get_session())}")
    return project_dir


def _resolve_file(project_dir: Path, file_stem: str) -> Path:
    """Resolve a file stem (e.g. 'main', 'startup') to a .py path in the project."""
    if file_stem == "main":
        path = plc_source_dir(project_dir) / "main.py"
    else:
        path = plc_source_dir(project_dir) / "subroutines" / f"{file_stem}.py"
    if not path.is_file():
        raise ValueError(
            f"There is no program named {file_stem!r}. Run 'rung list' to see the names."
        )
    return path


def _all_file_stems(project_dir: Path) -> list[str]:
    """Return all file stems: main + sorted subroutines."""
    stems = ["main"]
    sub_dir = plc_source_dir(project_dir) / "subroutines"
    if sub_dir.is_dir():
        stems.extend(p.stem for p in sorted(sub_dir.glob("*.py")) if p.stem != "__init__")
    return stems


def _get_before_files(project_dir: Path, *, analog_inputs: frozenset[str]) -> dict[str, str]:
    """Generate the 'before' state by round-tripping ladder CSVs through pyrung.

    Pass the channels that the workspace was generated with as *analog_inputs*. Otherwise
    the regenerated tags differ from the workspace's in their ``external`` flags.
    """
    from pyrung.click import ladder_to_pyrung_project

    csv_dir = project_dir / "csv"
    if not csv_dir.is_dir():
        raise ValueError("The workspace has no csv folder. Use Workspace > Reload from CLICK.")

    nickname_csv = csv_dir / "nicknames.csv" if (csv_dir / "nicknames.csv").exists() else None
    return ladder_to_pyrung_project(
        csv_dir, nickname_csv=nickname_csv, analog_inputs=analog_inputs, index=True
    )


def _parse_rung_selection(selection: str) -> list[int]:
    """Parse rung selection: r3, r1..5, r3,r7 -> list of 1-based rung numbers."""
    parts = selection.upper().replace("R", "").split(",")
    rungs: list[int] = []
    for part in parts:
        part = part.strip()
        if ".." in part:
            lo, hi = part.split("..", 1)
            rungs.extend(range(int(lo), int(hi) + 1))
        else:
            rungs.append(int(part))
    return rungs


def _preceding_comment_summaries(
    source: str,
    markers: list[tuple[int, int]],
) -> dict[int, str]:
    """Map rung start lines to same-level ``comment(...)`` summaries.

    Pyrung emits CLICK comment rows immediately before the rung or section they
    introduce. The summaries are only labels for ``rung list`` output. They play no
    part in how the rungs are numbered.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}

    comments: list[tuple[int, int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            continue
        call = node.value
        if not isinstance(call.func, ast.Name) or call.func.id != "comment" or not call.args:
            continue
        value = call.args[0]
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            continue
        summary = comment_summary(value.value)
        if summary:
            comments.append((node.lineno, node.col_offset, summary))

    result: dict[int, str] = {}
    previous_marker_line = 0
    for marker_line, marker_indent in markers:
        candidates = [
            (line, summary)
            for line, indent, summary in comments
            if previous_marker_line < line < marker_line and indent == marker_indent
        ]
        if candidates:
            result[marker_line] = max(candidates, key=lambda item: item[0])[1]
        previous_marker_line = marker_line
    return result


def _extract_rungs(
    source: str, rung_lines: Mapping[int, Sequence[int]]
) -> list[tuple[int, int | None, int | None, str]]:
    """Return the rungs of one program's *source*, in order of rung number.

    Each rung is (rung number, start line, end line, comment summary). The lines count from 0,
    and the end line is the start line of the next rung in the file, or the end of the file.
    *rung_lines* is the program's part of the exporter's manifest, as ``BundleSources.lines``
    returns it. It gives the rung numbers, as it does in Review Changes. If it is empty, the
    ``# Rn`` markers give them. A rung that the manifest lists with no line in *source*, such
    as a rung that a helper module builds, has no start line, no end line and no summary.
    """
    lines = source.splitlines()
    starts = {number: line - 1 for number, line in rung_start_lines(source, rung_lines).items()}
    numbers = sorted({*rung_lines, *starts})
    heads = sorted(set(starts.values()))
    preceding = _preceding_comment_summaries(
        source,
        [
            (line_index + 1, len(lines[line_index]) - len(lines[line_index].lstrip()))
            for line_index in heads
        ],
    )

    rungs: list[tuple[int, int | None, int | None, str]] = []
    for number in numbers:
        start = starts.get(number)
        if start is None:
            rungs.append((number, None, None, ""))
            continue
        end = next((head for head in heads if head > start), len(lines))
        comment = ""
        if start + 1 < len(lines):
            next_line = lines[start + 1].strip()
            if next_line.startswith("#"):
                comment = next_line.lstrip("# ")
            elif next_line.startswith('"""') or next_line.startswith("'"):
                comment = next_line.strip("\"' ")
        rungs.append((number, start, end, preceding.get(start + 1, comment)))
    return rungs


def _rung_numbering(
    project_dir: Path, path: Path, file_stem: str, source: str
) -> tuple[Mapping[int, Sequence[int]], str]:
    """Return the rung lines that number the rungs of *source*, and a note for ``rung list``.

    The rung lines come from the last export's ``rung_sources.json`` if ``src/plc`` reads the
    same as when that export read it, and nothing has written the manifest since. Otherwise
    they are an empty dict, and ``rung list`` reads the ``# Rn`` markers. The markers are
    also used when the manifest gives a rung a line in *source* that no ``with rung()``
    block holds. The note is empty when the numbers match what ``rung apply --select``
    counts. That is when they come from the export, or when ``src/plc`` is as ClickNick
    generated it.
    """
    name = path.name
    outside = False
    if plc_source_is_exported(project_dir):
        rung_lines = BundleSources.workspace(
            plc_source_dir(project_dir), project_dir / "csv_output"
        ).lines(_program_name(project_dir, file_stem))
        starts = rung_start_lines(source, rung_lines)
        outside = any(lines and number not in starts for number, lines in rung_lines.items())
        if rung_lines and not outside:
            return rung_lines, ""
    try:
        if not plc_source_is_modified(project_dir):
            return {}, ""
    except OSError:
        pass  # A file could not be read, so nothing shows that the markers are right
    if outside:
        return {}, (
            f"NOTE: These numbers come from the # R1, # R2, ... comments in {name}. The last "
            f"export ties a rung to a line of {name} that is not inside a with rung() block, so "
            "rung list cannot use that export. The comments can be out of date, so rung apply "
            "--select may count the rungs differently."
        )
    return {}, (
        f"NOTE: These numbers come from the # R1, # R2, ... comments in {name}. Those "
        "comments can be out of date, so rung apply --select may count the rungs differently. "
        "To number them as rung apply does, run rung apply or open Review Changes, then run "
        "rung list again."
    )


def _cmd_list(ctx: DispatchContext, parts: list[str]) -> str:
    file_stem = parts[0] if parts else None
    project_dir = _get_project_dir(ctx)

    if file_stem is None:
        return "files: " + ", ".join(_all_file_stems(project_dir))

    path = _resolve_file(project_dir, file_stem)
    source = path.read_text(encoding="utf-8")
    rung_lines, note = _rung_numbering(project_dir, path, file_stem, source)
    rungs = _extract_rungs(source, rung_lines)

    if not rungs:
        return f"{file_stem}: no rungs found"

    lines = [note] if note else []
    lines.append(f"{file_stem}: {len(rungs)} rungs")
    for rung_num, start, end, comment in rungs:
        if start is None or end is None:
            lines.append(f"  R{rung_num}: no source line in this file")
            continue
        desc = f"  R{rung_num}: {end - start} lines"
        if comment:
            desc += f"  # {comment}"
        lines.append(desc)
    return "\n".join(lines)


def _program_name(project_dir: Path, stem: str) -> str:
    """Name a source file's program the way a ladder CSV bundle names it."""
    if stem == "main":
        return "main.csv"
    return f"subroutines/{_get_csv_stem(project_dir, stem)}.csv"


def _describe_change(change: ProgramChange, *, new: bool) -> str:
    """Summarise a program's change: ``R3, R5..7; removes CLICK's R9``.

    A program that ClickNick cannot fully read in CLICK is pasted whole, and the summary says so.
    """
    from ..services.rung_diff import format_group, paste_groups

    if new:
        count = len(change.after)
        return f"new, {count} rung{'s' if count != 1 else ''}"

    def _runs(numbers: tuple[int, ...]) -> str:
        return ", ".join(format_group(group).upper() for group in paste_groups(numbers))

    parts: list[str] = []
    if change.changed:
        parts.append(_runs(change.changed))
    if change.removed:
        parts.append(f"removes CLICK's {_runs(change.removed)}")
    for unreadable, fault in ((False, "in an old encoding"), (True, "unreadable")):
        found = [item for item in change.legacy if item.unreadable is unreadable]
        stale = tuple(sorted({item.rung for item in found if item.rung is not None}))
        if stale:
            parts.append(f"CLICK's {_runs(stale)} {fault}")
        elif found:
            parts.append(f"CLICK's copy {fault}")
    if change.unreadable:
        parts.append("paste it whole")
    return "; ".join(parts)


def _no_changes(spacing: bool) -> str:
    """Return the reply when nothing that counts differs.

    *spacing* says whether comments that the command covers differ in spacing.
    """
    return f"(no changes)\n{_SPACING_NOTE}" if spacing else "(no changes)"


def _read_proposal(
    proposal_dir: Path, click_dir: Path
) -> tuple[list[ProposedProgram], BundleComparison]:
    """Read the export in *proposal_dir* and compare it with CLICK's program in *click_dir*.

    The comparison ignores comment spacing, as Review Changes does when it opens.
    """
    from ..services.rung_diff import IGNORE_COMMENT_SPACING, compare_bundle, load_bundle

    programs = load_bundle(proposal_dir)
    comparison = compare_bundle(programs, click_dir, ignore_spacing=IGNORE_COMMENT_SPACING)
    if not comparison.compared:
        raise ValueError("project_to_csv.py wrote no main.csv to csv_output")
    return programs, comparison


def _proposed_program(
    project_dir: Path,
    label: str,
    programs: Iterable[ProposedProgram],
    comparison: BundleComparison,
) -> tuple[ProposedProgram, ProgramChange]:
    """Return the exported program of the source file *label*, and its change, or raise."""
    _resolve_file(project_dir, label)
    name = _program_name(project_dir, label).casefold()
    program = next((item for item in programs if item.name.casefold() == name), None)
    if program is None:
        raise ValueError(f"{label} was not exported to csv_output")
    change = comparison.changes.get(program.name)
    if change is None:
        raise ValueError(
            f"{label}: {program.error or 'could not be compared with the program in CLICK'}"
        )
    return program, change


def _open_proposal(
    ctx: DispatchContext, parts: list[str], *, unsynced: bool = False
) -> tuple[str, int, tuple[list[ProposedProgram], BundleComparison]]:
    """Compare the exported proposal with CLICK's program and show it in Review Changes.

    The comparison ignores comment spacing, as the window does when it opens. If nothing else
    differs, the window still opens, because the user can turn that option off there. It also
    opens when *unsynced* says that the Address Editor holds edits to Sync, because its Tags
    row shows them.
    Return the reply, the number of rungs that the proposal changes, and the proposal with
    its comparison.
    """
    from ..ladder.program import delete_subroutine
    from ..services.rung_diff import WORKSPACE_SOURCE, BundleSources, render_diff

    file_stem = None
    selection = None

    i = 0
    while i < len(parts):
        if parts[i] == "--select" and i + 1 < len(parts):
            selection = parts[i + 1]
            i += 2
        elif file_stem is None:
            file_stem = parts[i]
            i += 1
        else:
            raise ValueError(f"unexpected argument: {parts[i]}")

    project_dir = _get_project_dir(ctx)
    click_dir = project_dir / "csv"
    if not click_dir.is_dir():
        raise ValueError("The workspace has no csv folder. Use Workspace > Reload from CLICK.")
    proposal_dir = project_dir / "csv_output"
    source_dir = plc_source_dir(project_dir)
    proposal = programs, comparison = _read_proposal(proposal_dir, click_dir)

    if file_stem is None and selection is None:
        stems = {
            _program_name(project_dir, stem).casefold(): stem
            for stem in _all_file_stems(project_dir)
        }
        changed: list[str] = []
        staged_rungs = 0
        main_differs = False
        for program in programs:
            change = comparison.changes.get(program.name)
            if change is None or not change.differs:
                continue
            main_differs = main_differs or program.name.casefold() == "main.csv"
            staged_rungs += len(change.changed) + len(change.removed)
            stem = stems.get(program.name.casefold(), Path(program.name).stem)
            new = program.name in comparison.missing_in_click
            changed.append(f"  {stem}: {_describe_change(change, new=new)}")
        lines = ["changed files:", *changed] if changed else []
        if comparison.only_in_click:
            only = ", ".join(Path(name).stem for name in sorted(comparison.only_in_click))
            # A change to CLICK's main program by hand would move the rungs that main's
            # steps in Review Changes name.
            lead = (
                "first paste main's changes in Review Changes. Then, in CLICK, "
                if main_differs
                else "do this in CLICK: "
            )
            lines.append(
                f"only in CLICK: {only}. To delete a subroutine that you no longer use, "
                f"{lead}{delete_subroutine('the subroutine')}."
            )
        spacing = any(change.spacing_only for change in comparison.changes.values())
        if ctx.show_proposal is not None:
            ctx.show_proposal(
                proposal_dir, source_dir, None, None, bool(lines) or spacing or unsynced
            )
        return "\n".join(lines) or _no_changes(spacing), staged_rungs, proposal

    label = file_stem or "main"
    program, change = _proposed_program(project_dir, label, programs, comparison)

    rungs = _parse_rung_selection(selection) if selection else None
    if not (change.touches(rungs) if rungs else change.differs):
        spacing = bool(set(rungs or change.spacing_only).intersection(change.spacing_only))
        if ctx.show_proposal is not None:
            ctx.show_proposal(proposal_dir, source_dir, None, None, spacing or unsynced)
        return _no_changes(spacing), 0, proposal
    if change.unreadable:
        # A program that ClickNick cannot fully read in CLICK is pasted whole.
        rungs = None

    staged_rungs = len(rungs) if rungs else len(change.changed) + len(change.removed)
    if ctx.show_proposal is None:
        diff = render_diff(
            change,
            program.name,
            before=BundleSources.round_trip(click_dir),
            after=BundleSources.workspace(source_dir, proposal_dir),
            selected=rungs,
            source=WORKSPACE_SOURCE,
        )
        return diff, staged_rungs, proposal

    ctx.show_proposal(proposal_dir, source_dir, program.name, rungs, True)
    if rungs:
        what = f"{len(rungs)} selected rung{'s' if len(rungs) != 1 else ''}"
    else:
        what = _describe_change(change, new=program.name in comparison.missing_in_click)
    return f"OK: opened Review Changes for {label} ({what})", staged_rungs, proposal


def _export_script(project_dir: Path) -> Path:
    """Return the workspace's ``project_to_csv.py``, or raise if there is none."""
    script = project_dir / "project_to_csv.py"
    if not script.is_file():
        raise ValueError(
            "The workspace has no project_to_csv.py. Use Workspace > Reload from CLICK."
        )
    return script


def _run_script(project_dir: Path, script: Path, source_root: Path | None = None) -> None:
    """Run *script* in ``_export_worker`` with the workspace's code, or raise with its error.

    *source_root* is the folder that holds the ``plc`` package to export, such as
    ``backup/src``. The default is the workspace's ``src``.
    """
    import os
    import subprocess

    env = project_environment(project_dir)
    if source_root is not None:
        env["PYTHONPATH"] = os.pathsep.join((str(source_root), env["PYTHONPATH"]))
    try:
        result = subprocess.run(
            [headless_python(), "-m", "clicknick.live.rung_commands", "--export", str(script)],
            cwd=str(project_dir),
            env=env,
            creationflags=NO_WINDOW,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("project_to_csv.py did not finish in 60 seconds.") from None
    if result.returncode != 0:
        raise ValueError(
            result.stderr.strip() or f"project_to_csv.py exited with code {result.returncode}"
        )


def _export_to(project_dir: Path, folder: Path) -> Path:
    """Export the workspace's ``src/plc`` to ``csv_output/`` in *folder*, and return that dir.

    The workspace's own ``csv_output/`` stays as it is, because an open Review Changes window
    may read it again. The export script writes beside itself, so a copy of it runs in *folder*.
    """
    script = _export_script(project_dir)
    copy = folder / script.name
    copy.write_bytes(script.read_bytes())
    try:
        _run_script(project_dir, copy)
    except ValueError as exc:
        # Name the script that the user has. The copy is gone by the time they read this.
        raise ValueError(str(exc).replace(str(copy), str(script))) from None
    return folder / "csv_output"


def backup_differs_from_click(project_dir: Path, click_dir: Path) -> bool:
    """Return whether the newest backup of ``src/plc`` holds rungs that CLICK's last save lacks.

    A build backs up the edits before every save that replaces them, so most backups hold
    rungs that CLICK already has. This exports the backup to a temporary folder and compares
    it with *click_dir*, as Review Changes would. Return False without a backup, and when
    the export or the comparison fails.
    """
    from ..services.project_workspace import plc_backup_dir

    backup = plc_backup_dir(project_dir)
    if not backup.is_dir():
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="clicknick_backup_") as folder:
            script = _export_script(project_dir)
            copy = Path(folder) / script.name
            copy.write_bytes(script.read_bytes())
            _run_script(project_dir, copy, source_root=backup.parent)
            _programs, comparison = _read_proposal(Path(folder) / "csv_output", click_dir)
    except (OSError, ValueError):
        return False
    return bool(comparison.missing_in_click) or any(
        change.differs for change in comparison.changes.values()
    )


def _run_export(project_dir: Path) -> Path:
    """Run ``project_to_csv.py`` to regenerate ``csv_output/``; return that dir.

    Used by ``rung apply`` to produce the proposed ladder and nickname CSVs.
    This removes CSVs that an earlier export left and this one did not write again. A
    subroutine deleted from the source then does not stay in the proposal.

    While the script runs, the earlier ``rung_sources.json`` and its record are set aside
    (``exported_plc_source_set_aside``). On success this records the ``src/plc`` that it read
    and the ``rung_sources.json`` that the script wrote (``record_exported_plc_source``), for
    ``rung list``. On failure or a timeout it raises, and puts the earlier manifest and
    record back. It removes no CSV. The CSVs that the script wrote before it failed stay,
    beside the earlier CSVs that it did not write again.

    The script runs in ``_export_worker``. If pyrung refuses the export because the source
    holds ``undecoded()``, the error names each rung that the call stands in for.
    """
    script = _export_script(project_dir)
    output_dir = project_dir / "csv_output"
    earlier = {path: path.stat().st_mtime_ns for path in output_dir.rglob("*.csv")}
    # Hash src/plc before the export runs. An edit during the export then fails to match
    # the record, and rung list reads the markers.
    try:
        read: dict[str, str] | None = plc_source_fingerprint(project_dir)
    except OSError:
        read = None  # Without a record, rung list reads the markers

    with exported_plc_source_set_aside(project_dir) as aside:
        _run_script(project_dir, script)
    for path, written in earlier.items():
        try:
            if path.stat().st_mtime_ns == written:
                path.unlink()
        except OSError:
            pass  # Already gone, or open elsewhere. A file open elsewhere stays in the proposal.
    # If rung_sources.json or its record could not be moved aside, write no record
    record_exported_plc_source(project_dir, read if aside else None)
    return output_dir


def _export_worker(script: Path) -> None:
    """Run the workspace's *script*, ``project_to_csv.py``, as Python runs a script.

    pyrung's export refuses ``undecoded()``. If the program holds one when the export fails,
    print ``export_stop_refusal`` and exit with code 1. That text names CLICK's program and
    rung for each call. pyrung's own text leaves out the subroutine's name, and it suggests
    removing the rung. Any other failure raises as the script raised it.
    """
    import runpy

    from pyrung import Program
    from pyrung.click import LadderExportError

    from ..services.analysis_service import export_stop_refusal, undecoded_rungs_in

    # The script sees the arguments that Python gives a script run on its own
    sys.argv = [str(script)]
    try:
        runpy.run_path(str(script), run_name="__main__")
    except LadderExportError:
        # pyrung's generated project_to_csv.py exports the logic of plc.main.
        logic = getattr(sys.modules.get("plc.main"), "logic", None)
        rungs = undecoded_rungs_in(logic) if isinstance(logic, Program) else ()
        if not rungs:
            raise
        print(export_stop_refusal(rungs), file=sys.stderr)
        raise SystemExit(1) from None


def _source_is_modified(project_dir: Path) -> bool:
    """Return whether ``src/plc`` may differ from what ClickNick generated."""
    try:
        return plc_source_is_modified(project_dir)
    except OSError:
        return True  # A file could not be read, so nothing shows that it is unmodified


def _connected_session(ctx: DispatchContext) -> ConnectionSession:
    """Return the connected window's session, or raise."""
    from ..connection_session import no_workspace_reason

    session = ctx.get_session()
    if session is None:
        raise ValueError(no_workspace_reason(None))
    return session


def _describe_program_diff(
    program: ProposedProgram,
    change: ProgramChange | None,
    *,
    new: bool,
    before: BundleSources,
    after: BundleSources,
) -> tuple[str, bool]:
    """Return what ``rung diff`` says about one program, and whether it differs.

    *change* is None if the exported CSV could not be read. *new* says that CLICK lacks the
    program.
    """
    from ..services.rung_diff import (
        WORKSPACE_SOURCE,
        difference_reasons,
        format_group,
        ignored_differences,
        paste_groups,
        render_diff,
    )

    stem = Path(program.name).stem
    if change is None:
        return f"{stem}: ClickNick could not read the exported CSV: {program.error}", True
    lines: list[str] = []
    differs = change.differs or new
    if differs:
        diff = render_diff(
            change, program.name, before=before, after=after, source=WORKSPACE_SOURCE
        )
        if diff:
            lines.append(diff.rstrip("\n"))
        if new:
            lines.append(f"{stem} is not in CLICK yet.")
        reasons = difference_reasons(change)
        if reasons:
            lines += [f"why {stem} differs:", *(f"  {reason}" for reason in reasons)]
    for reason, numbers in ignored_differences(change).items():
        where = ", ".join(format_group(group).upper() for group in paste_groups(numbers))
        lines.append(f"{stem} {where}: {reason} (rung apply ignores this)")
    lines.extend(
        "cannot tell: ClickNick could not read "
        + (f"the comment of CLICK's R{number}" if number else "a comment in CLICK")
        + f" in {stem}"
        for number in change.unread_comments_before
    )
    return "\n".join(lines), differs


def _cmd_diff(ctx: DispatchContext, parts: list[str]) -> str:
    """Show how ``src/plc`` differs from CLICK's program, and why.

    This exports the source to a temporary folder. It stages nothing and opens no window.
    """
    if len(parts) > 1 or any(part.startswith("-") for part in parts):
        raise ValueError("usage: rung diff [file]")
    _get_project_dir(ctx)
    saved = _connected_session(ctx).saved_program()
    if saved.csv_dir is None:
        raise ValueError(saved.note)
    click_dir = saved.csv_dir
    project_dir = click_dir.parent
    if not _source_is_modified(project_dir):
        return (
            "src/plc is what ClickNick generated from CLICK's last save, so there is nothing to "
            "compare. To check staged rungs after a save, use rung verify."
        )
    with tempfile.TemporaryDirectory(prefix="clicknick_diff_") as folder:
        proposal_dir = _export_to(project_dir, Path(folder))
        programs, comparison = _read_proposal(proposal_dir, click_dir)
        after = BundleSources.workspace(plc_source_dir(project_dir), proposal_dir)
    if parts:
        programs = [_proposed_program(project_dir, parts[0], programs, comparison)[0]]

    before = BundleSources.round_trip(click_dir)
    found = [
        _describe_program_diff(
            program,
            comparison.changes.get(program.name),
            new=program.name in comparison.missing_in_click,
            before=before,
            after=after,
        )
        for program in programs
    ]
    blocks = [text for text, _differs in found if text]
    if comparison.only_in_click and not parts:
        only = ", ".join(Path(name).stem for name in sorted(comparison.only_in_click))
        blocks.append(f"only in CLICK: {only}")
    elif not any(differs for _text, differs in found):
        blocks.insert(0, "(no changes)")
    from .tag_commands import unstaged_tags_note

    if note := unstaged_tags_note(ctx, project_dir):
        blocks.append(note)
    return "\n".join(blocks)


def _describe_check(check: StagedCheck, when: str, nicknames: Mapping[str, str]) -> str:
    """Return the reply of ``rung verify``."""
    from ..services.rung_diff import rung_text

    def _lines(name: str, rungs: Iterable[NumberedRung]) -> list[str]:
        stem = Path(name).stem
        return [f"  {stem} R{number}: {rung_text(rung, nicknames)}" for number, rung in rungs]

    if check.staged:
        noun, verb = ("rung", "is") if check.staged == 1 else ("rungs", "are")
        readable = " that ClickNick could read" if check.export_unreadable else ""
        result = [
            f"{check.present} of {check.staged} staged {noun}{readable} {verb} in CLICK "
            f"(rung apply {when})."
        ]
    else:
        result = [f"rung apply {when} staged no rungs to paste."]

    missing: list[str] = []
    unsure: list[str] = []
    extra: list[str] = []
    for item in check.programs:
        missing += _lines(item.name, item.missing)
        unsure += [f"  {Path(item.name).stem}: {doubt}" for doubt in item.doubts]
        unsure += _lines(item.name, item.unsure)
        extra += _lines(item.name, item.extra)
    if missing:
        result += ["missing:", *missing]
    if unsure:
        result += ["cannot tell:", *unsure]
    result += [
        f"NOTE: {Path(item.name).stem}: {note}" for item in check.programs for note in item.notes
    ]
    if missing or any(item.unsure for item in check.programs):
        result.append("The list includes rungs you skipped or did not select.")
    if extra:
        result += ["CLICK still has:", *extra]
    if check.only_in_click:
        only = ", ".join(
            Path(name).stem + (" (not there at rung apply)" if name in check.new_in_click else "")
            for name in check.only_in_click
        )
        result.append(f"only in CLICK: {only}")
    return "\n".join(result)


def _cmd_verify(ctx: DispatchContext, parts: list[str]) -> str:
    """Say which rungs of the last ``rung apply`` CLICK's last save holds.

    Raise ValueError if one of them is missing, if CLICK's program differs in another way, or if
    ClickNick cannot tell.
    """
    from ..services.rung_diff import click_nicknames
    from ..services.rung_verify import check_staged

    if parts:
        raise ValueError("usage: rung verify")
    session = _connected_session(ctx)
    staged = session.staged_export
    if staged is None:
        project_dir = getattr(ctx.analysis, "project_dir", None)
        edited = project_dir is not None and _source_is_modified(project_dir)
        raise ValueError(
            "Nothing staged in this session." + (" Run rung apply first." if edited else "")
        )
    saved = session.saved_program()
    if saved.building:
        raise WorkspaceBusyError(getattr(ctx.analysis, "project_dir", None) or "the workspace")
    if session.scr_watcher is not None:
        try:
            just_saved = session.scr_watcher.has_unseen_change()
        except OSError as exc:
            raise ValueError(
                "ClickNick cannot read CLICK's saved files. Save in CLICK, then try again."
            ) from exc
        if just_saved:
            raise ValueError("CLICK just saved. Try again in a few seconds.")
    when = f"{staged.staged_at:%H:%M}"
    if saved.save_count == staged.save_count:
        raise ValueError(f"ClickNick has seen no CLICK save since rung apply at {when}.")
    if saved.csv_dir is None:
        raise ValueError(saved.note)
    check = check_staged(staged, saved.csv_dir)
    reply = _describe_check(check, when, click_nicknames(saved.csv_dir))
    if not check.ok:
        raise ValueError(reply)
    return reply


def _cmd_apply(ctx: DispatchContext, parts: list[str]) -> str:
    from ..services.rung_verify import StagedExport

    project_dir = _get_project_dir(ctx)
    session = ctx.get_session()
    # Read the count first. A save that ClickNick sees while Review Changes opens then counts
    # as a save since this command.
    save_count = session.saved_program().save_count if session is not None else 0
    modified = _source_is_modified(project_dir)
    pending_dir = _run_export(project_dir)
    # Stage the tags before Review Changes opens, so the window starts on its Tags row
    from .tag_commands import show_staged_tags, stage_tags_for_rung_apply

    staged_tags = stage_tags_for_rung_apply(ctx, project_dir)
    store = ctx.store
    unsynced = store is not None and bool(store.get_dirty_keys())
    try:
        proposal_status, staged_rungs, (programs, comparison) = _open_proposal(
            ctx, parts, unsynced=unsynced
        )
    except ValueError as exc:
        if not staged_tags.startswith("Staged"):
            raise
        # No window shows the tags that were staged, so open the Address Editor on them
        where = show_staged_tags(ctx, in_review_changes=False)
        raise ValueError(f"{exc} {staged_tags} {where}") from exc
    if session is not None and modified:
        staged = StagedExport.of(programs, comparison, save_count=save_count, staged_at=_now())
        if staged.has_changes:
            session.staged_export = staged
    ctx.staged_rungs = staged_rungs
    if ctx.record_staged_rungs is not None:
        ctx.record_staged_rungs(staged_rungs)
    reply = f"OK: wrote ladder CSVs to {pending_dir}\n{proposal_status}"
    if staged_tags.startswith("Staged"):
        reply += f"\n{staged_tags} {show_staged_tags(ctx, in_review_changes=True)}"
    elif staged_tags:
        reply += f"\n{staged_tags}"
    return reply


_SUBCOMMANDS = {
    "list": _cmd_list,
    "diff": _cmd_diff,
    "apply": _cmd_apply,
    "verify": _cmd_verify,
}


def dispatch_rung(ctx: DispatchContext, parts: list[str]) -> str:
    """Route ``rung <subcommand> ...`` to the right handler."""
    if not parts:
        raise ValueError(f"usage: rung <subcommand> ...  (subcommands: {', '.join(_SUBCOMMANDS)})")

    sub = parts[0].lower()
    handler = _SUBCOMMANDS.get(sub)
    if handler is None:
        raise ValueError(f"unknown rung subcommand {sub!r} (expected: {', '.join(_SUBCOMMANDS)})")
    return handler(ctx, parts[1:])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--export"] and len(sys.argv) == 3:
        _export_worker(Path(sys.argv[2]))
