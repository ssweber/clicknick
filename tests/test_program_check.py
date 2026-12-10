"""Tests for the agent-facing Check Program command."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pyrung.validation import FindingDisplay, ValidationReport

from clicknick.live.dispatch import DispatchContext, dispatch
from clicknick.services.program_check import format_validation_report, run_project_check


class _Analysis:
    is_available = True

    def __init__(self, project_dir):
        self.project_dir = project_dir


class _Store:
    user_overrides = {}

    def get_dirty_keys(self) -> set[int]:
        return set(self.user_overrides)


class _Finding:
    code = "CMP_EXAMPLE"
    target_name = "State"
    severity = "advisory"
    display = FindingDisplay(
        code=code,
        severity=severity,
        problem="State is compared directly in several rungs.",
        hint="decode frequently used choices into Bool tags",
    )
    message = display.as_text()


def test_format_validation_report_passes_clean_program() -> None:
    assert format_validation_report(ValidationReport(findings=())) == (
        "Check Program: all checks passed"
    )


def test_format_validation_report_includes_structured_finding() -> None:
    report = ValidationReport(findings=(_Finding(),))

    text = format_validation_report(report)

    assert text.startswith("Check Program: 1 advisory")
    assert "advisory[CMP_EXAMPLE] CMP_EXAMPLE" in text
    assert "State is compared directly in several rungs." in text
    assert "decode frequently used choices into Bool tags" in text


def test_run_project_check_uses_isolated_project_environment(tmp_path, monkeypatch) -> None:
    main_file = tmp_path / "src" / "plc" / "main.py"
    main_file.parent.mkdir(parents=True)
    main_file.write_text("logic = object()\n", encoding="utf-8")
    calls = []

    def _run(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0, stdout="Check Program: all checks passed\n", stderr="")

    monkeypatch.setattr("clicknick.services.program_check.subprocess.run", _run)

    assert run_project_check(tmp_path) == "Check Program: all checks passed"
    command = calls[0][0][0]
    assert command[-3:] == ["-m", "clicknick.services.program_check", "--worker"]
    assert calls[0][1]["cwd"] == str(tmp_path)
    assert str(tmp_path / "src") in calls[0][1]["env"]["PYTHONPATH"]


def test_run_project_check_reports_worker_failure(tmp_path, monkeypatch) -> None:
    main_file = tmp_path / "src" / "plc" / "main.py"
    main_file.parent.mkdir(parents=True)
    main_file.write_text("broken source\n", encoding="utf-8")
    monkeypatch.setattr(
        "clicknick.services.program_check.subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=1, stdout="", stderr="SyntaxError: invalid syntax\n"
        ),
    )

    with pytest.raises(ValueError, match="SyntaxError: invalid syntax"):
        run_project_check(tmp_path)


def test_dispatch_check_lints_editable_project(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "clicknick.services.program_check.run_project_check",
        lambda project_dir: f"checked {project_dir}",
    )
    ctx = DispatchContext(store=_Store(), analysis=_Analysis(tmp_path))

    assert dispatch(ctx, "check").startswith(f"checked {tmp_path}")


def test_dispatch_check_prints_the_build_warning_as_a_note(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "clicknick.services.program_check.run_project_check",
        lambda project_dir: f"checked {project_dir}",
    )
    analysis = _Analysis(tmp_path)
    analysis.build_warning = "ClickNick could not read the hardware."
    ctx = DispatchContext(store=_Store(), analysis=analysis)

    assert dispatch(ctx, "check").startswith(
        f"NOTE: ClickNick could not read the hardware.\nchecked {tmp_path}"
    )


def test_dispatch_check_starts_every_line_of_the_build_warning_with_note(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(
        "clicknick.services.program_check.run_project_check",
        lambda project_dir: f"checked {project_dir}",
    )
    analysis = _Analysis(tmp_path)
    analysis.build_warning = (
        "ClickNick could not read the hardware.\n\n"
        "pyrung warned about CLICK's program while it built the workspace:\n"
        "- First warning.\n"
        "- Second warning."
    )
    ctx = DispatchContext(store=_Store(), analysis=analysis)

    assert dispatch(ctx, "check").startswith(
        "NOTE: ClickNick could not read the hardware.\n"
        "NOTE: pyrung warned about CLICK's program while it built the workspace:\n"
        "NOTE: - First warning.\n"
        "NOTE: - Second warning.\n"
        f"checked {tmp_path}"
    )


def test_dispatch_check_refreshes_app_defaults_before_running(tmp_path, monkeypatch):
    from pyrung.validation import CheckConfig, load_check_config

    from clicknick.services.program_check_selection import ProgramCheckSelection

    selection = ProgramCheckSelection(appdata=tmp_path / "settings")
    project = tmp_path / "generated"
    selection.sync(project)
    selection.save(CheckConfig(select=()))
    analysis = _Analysis(project)
    analysis.check_selection = selection

    def run(project_dir):
        assert load_check_config(project_dir / "pyproject.toml") == CheckConfig(select=())
        return "current defaults"

    monkeypatch.setattr("clicknick.services.program_check.run_project_check", run)
    ctx = DispatchContext(store=_Store(), analysis=analysis)
    assert dispatch(ctx, "check").startswith("current defaults")


def test_dispatch_check_names_the_checks_it_removed_from_the_selection(tmp_path, monkeypatch):
    from clicknick.services.program_check_selection import ProgramCheckSelection

    appdata = tmp_path / "settings"
    appdata.mkdir()
    (appdata / "check-defaults.toml").write_text(
        '[tool.pyrung.check]\nselect = ["CMP", "OLD_RULE"]\n', encoding="utf-8"
    )
    project = tmp_path / "generated"
    project.mkdir()
    analysis = _Analysis(project)
    analysis.check_selection = ProgramCheckSelection(appdata=appdata)
    monkeypatch.setattr("clicknick.services.program_check.run_project_check", lambda _dir: "ran")
    ctx = DispatchContext(store=_Store(), analysis=analysis)

    first = dispatch(ctx, "check")

    assert first.startswith("NOTE: pyrung has no check named OLD_RULE, so ClickNick removed it ")
    assert first.split("\n")[1].startswith("ran")
    assert dispatch(ctx, "check").startswith("ran")


# src/plc/main.py as ladder_to_pyrung writes it for a main program whose CLICK rung 2 laddercodec
# could not decode
_MAIN_WITH_A_MARKER = """from pyrung import Bool, Program, out, rung
from pyrung.click import undecoded

with Program(strict=False) as logic:
    with rung(Bool("Permit")):
        out(Bool("Enable"))
    with rung():
        undecoded("bad record", rung=1, stop="end")
    with rung(Bool("Enable")):
        out(Bool("Late"))
"""


def test_check_stop_notes_name_the_program_and_clicks_rung() -> None:
    from clicknick.services.analysis_service import UndecodedRung
    from clicknick.services.program_check import check_stop_notes

    paste = (
        "To include the rest, click that rung's number in CLICK to select the rung. Then paste "
        "the rung again and save."
    )
    assert check_stop_notes([UndecodedRung("Main Program", 2), UndecodedRung("Fill", 4)]) == [
        "ClickNick could not read rung 2 of Main Program. In Main Program, the checks cover only "
        f"the rungs before it. {paste}",
        "ClickNick could not read rung 4 of Fill. In Fill, the checks cover only the rungs before "
        f"it. {paste}",
    ]


def test_the_cli_check_notes_each_rung_where_the_checks_stop(tmp_path, monkeypatch, capsys):
    """clicknick-cli check reads src/plc/main.py, so its notes come from that file."""
    import sys

    from clicknick.services import program_check

    main_file = tmp_path / "src" / "plc" / "main.py"
    main_file.parent.mkdir(parents=True)
    (main_file.parent / "__init__.py").write_text("", encoding="utf-8")
    main_file.write_text(_MAIN_WITH_A_MARKER, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path / "src"))
    for name in ("plc", "plc.main"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    try:
        program_check._worker()
    finally:
        # Leave no plc package from tmp_path for a later import of plc.main to find
        for name in ("plc", "plc.main"):
            sys.modules.pop(name, None)

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == (
        "NOTE: ClickNick could not read rung 2 of Main Program. In Main Program, the checks cover "
        "only the rungs before it. To include the rest, click that rung's number in CLICK to "
        "select the rung. Then paste the rung again and save."
    )
    assert lines[1].startswith("Check Program: ")


def test_dispatch_check_list_marks_the_checks_that_the_workspace_selects(tmp_path) -> None:
    from pyrung.validation import CheckConfig, ordered_rules, save_check_config

    rules = ordered_rules()
    picked, other = rules[0], rules[1]
    save_check_config(tmp_path / "pyproject.toml", CheckConfig(select=(picked.code,)))
    ctx = DispatchContext(store=_Store(), analysis=_Analysis(tmp_path))

    lines = dispatch(ctx, "check --list").splitlines()

    assert f"[x] {picked.code} ({picked.severity}" in lines[0]
    assert lines[0].endswith(f": {picked.title}")
    assert lines[1].startswith(f"[ ] {other.code} ({other.severity}")
    assert lines[len(rules)] == (
        f"1 of {len(rules)} checks run. The engineer chooses them in "
        "Tools > Check Program > Choose Checks."
    )


def test_dispatch_check_list_without_a_selection_marks_the_default_checks(tmp_path) -> None:
    from pyrung.validation import ordered_rules

    ctx = DispatchContext(store=_Store(), analysis=_Analysis(tmp_path))

    lines = dispatch(ctx, "check --list").splitlines()

    rules = ordered_rules()
    for line, rule in zip(lines[: len(rules)], rules, strict=True):
        assert line.startswith("[x]" if rule.default_on else "[ ]")
        assert (", on by default)" in line) == rule.default_on


def test_dispatch_check_refuses_an_unknown_option(tmp_path) -> None:
    ctx = DispatchContext(store=_Store(), analysis=_Analysis(tmp_path))

    with pytest.raises(ValueError, match=r"usage: check \[--list\]"):
        dispatch(ctx, "check --all")


def test_dispatch_check_list_in_a_temporary_workspace_marks_the_app_defaults(tmp_path) -> None:
    from pyrung.validation import CheckConfig, ordered_rules

    from clicknick.services.program_check_selection import ProgramCheckSelection

    rules = ordered_rules()
    selection = ProgramCheckSelection(appdata=tmp_path / "settings")
    project = tmp_path / "generated"
    selection.sync(project)
    # The defaults change after the first sync. check --list shows the new ones, as check does.
    selection.save(CheckConfig(select=(rules[2].code,)))
    analysis = _Analysis(project)
    analysis.check_selection = selection
    ctx = DispatchContext(store=_Store(), analysis=analysis)

    lines = dispatch(ctx, "check --list").splitlines()

    assert [line[:3] for line in lines[: len(rules)]] == [
        "[x]" if rule is rules[2] else "[ ]" for rule in rules
    ]


def test_dispatch_check_list_names_and_leaves_out_a_rule_that_pyrung_does_not_know(
    tmp_path,
) -> None:
    from pyrung.validation import ordered_rules

    from clicknick.services.program_check_selection import ProgramCheckSelection

    rules = ordered_rules()
    project = tmp_path / "workspace"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        f'[tool.pyrung.check]\nselect = ["{rules[0].code}", "OLD_RULE"]\n', encoding="utf-8"
    )
    analysis = _Analysis(project)
    analysis.check_selection = ProgramCheckSelection(project, appdata=tmp_path / "settings")
    ctx = DispatchContext(store=_Store(), analysis=analysis)

    lines = dispatch(ctx, "check --list").splitlines()

    assert lines[0].startswith("NOTE: pyrung has no check named OLD_RULE")
    assert [line[:3] for line in lines[1 : len(rules) + 1]] == [
        "[x]" if rule is rules[0] else "[ ]" for rule in rules
    ]
