"""Shared program-check reporting for the GUI and live CLI."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from .project_workspace import NO_WINDOW, headless_python, project_environment

if TYPE_CHECKING:
    from collections.abc import Iterable

    from pyrung import Program
    from pyrung.validation import CheckConfig, ValidationReport

    from .analysis_service import ProgramStop


def check_stop_notes(rungs: Iterable[ProgramStop]) -> list[str]:
    """Return a line for each rung in *rungs*. The line says that the checks stop at that rung.

    The line also says why the program stops there, and how to fix the rung in CLICK.
    """
    from .analysis_service import stop_fixes, stop_reasons

    return [
        f"{stop_reasons([rung])} In {rung.program}, the checks cover only the rungs before it. "
        + stop_fixes([rung], "To include the rest, ")
        for rung in rungs
    ]


def format_validation_report(report: ValidationReport) -> str:
    """Render Check Program findings as compact, agent-readable text."""
    from pyrung.validation import ordered_rules

    # The Check Program window groups the findings the same way.
    grouped = report.grouped()
    checked = getattr(report, "checked_rules", None)
    if not grouped:
        if checked is None:
            return "Check Program: all checks passed"
        if not checked:
            return "Check Program: no checks selected"
        passed = len(checked)
        not_run = len(ordered_rules()) - passed
        return (
            f"Check Program: the {passed} selected {_checks(passed)} passed. "
            f"{not_run} {_checks(not_run)} {_were(not_run)} not run."
        )

    specs = ordered_rules()
    known = {spec.code for spec in specs}
    rows = [(spec.code, spec.title, spec.severity) for spec in specs]
    rows.extend(
        (code, code, grouped[code][0].severity) for code in sorted(grouped) if code not in known
    )

    by_severity: dict[str, int] = {}
    for code, _title, severity in rows:
        count = len(grouped.get(code, ()))
        if count:
            by_severity[severity] = by_severity.get(severity, 0) + count
    summary = ", ".join(
        f"{count} {severity if count == 1 else 'advisories' if severity == 'advisory' else severity + 's'}"
        for severity in ("error", "warning", "info", "advisory")
        if (count := by_severity.get(severity, 0))
    )

    lines = [f"Check Program: {summary}"]
    if checked is not None:
        ran = len(checked)
        not_run = len(ordered_rules()) - ran
        lines.append(f"{ran} {_checks(ran)} ran. {not_run} {_were(not_run)} not run.")
    for code, title, severity in rows:
        displays = grouped.get(code, ())
        if not displays:
            continue
        lines.append(f"\n{severity}[{code}] {title}")
        for display in displays:
            text = display.as_text()
            if text:
                lines.append(text)
    return "\n".join(lines)


def _checks(count: int) -> str:
    return "check" if count == 1 else "checks"


def _were(count: int) -> str:
    return "was" if count == 1 else "were"


def run_project_check(project_dir: Path) -> str:
    """Lint the editable ``src/plc`` proposal in an isolated process."""
    main_file = project_dir / "src" / "plc" / "main.py"
    if not main_file.is_file():
        raise ValueError(
            "The workspace has no src/plc/main.py. Use Workspace > Reload from CLICK to "
            "generate it again."
        )

    result = subprocess.run(
        [headless_python(), "-m", "clicknick.services.program_check", "--worker"],
        cwd=str(project_dir),
        env=project_environment(project_dir),
        creationflags=NO_WINDOW,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if result.returncode != 0:
        raise ValueError(
            result.stderr.strip() or f"Check Program exited with code {result.returncode}"
        )
    return result.stdout.strip()


def _worker() -> None:
    """Import the proposal and print its validation report."""
    from plc.main import logic
    from pyrung import Program

    if not isinstance(logic, Program):
        raise TypeError(
            "src/plc/main.py must define logic as a pyrung Program. It defines a "
            f"{type(logic).__name__}."
        )
    from pyrung.validation import CheckConfig, load_check_config

    # The worker runs in the workspace folder, beside its csv/
    config = load_check_config(Path.cwd() / "pyproject.toml") or CheckConfig()
    print(project_check_text(logic, config, Path.cwd() / "csv"))


def check_list_text(config: CheckConfig) -> str:
    """Return a line for each check that pyrung has, in the order and with the titles that Choose Checks shows.

    ``[x]`` marks a check that *config* selects, so that ``check`` runs it.
    """
    from pyrung.validation import ordered_rules

    selected = config.resolve()
    rules = ordered_rules()
    lines = [
        f"{'[x]' if rule.code in selected else '[ ]'} {rule.code} ({rule.severity}"
        f"{', on by default' if rule.default_on else ''}): {rule.title}"
        for rule in rules
    ]
    runs = sum(rule.code in selected for rule in rules)
    lines.append(
        f"{runs} of {len(rules)} {_checks(len(rules))} run. The engineer chooses them in "
        "Tools > Check Program > Choose Checks."
    )
    return "\n".join(lines)


def project_check_text(logic: Program, config: CheckConfig, csv_dir: Path | None) -> str:
    """Check *logic* with the checks that *config* selects, and return the report as text.

    The text starts with a ``NOTE:`` line for each rung that pyrung's ``undecoded()`` or
    ``as_drawn()`` marker stands in for. The checks stop at that rung. *csv_dir* holds the
    CSVs that the build read from CLICK, which give CLICK's number for an ``as_drawn()`` rung
    (``program_stops_in``).
    """
    from .analysis_service import program_stops_in

    notes = "".join(
        f"NOTE: {note}\n" for note in check_stop_notes(program_stops_in(logic, csv_dir))
    )
    return notes + format_validation_report(logic.check(select=set(config.resolve())))


if __name__ == "__main__":
    _worker()
