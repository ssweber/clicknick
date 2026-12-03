"""Tests of ``rung diff`` and ``rung verify``. ``test_rung_verify_oracle.py`` tests the count."""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from laddercodec import Coil, Math, Rung, write_csv

from clicknick.connection_session import ClickConnection, ConnectionSession
from clicknick.ladder.program import (
    LEGACY_ENCODINGS_FILE,
    STAND_IN_COMMENT,
    UNREAD_COMMENTS_FILE,
    LegacyEncoding,
    UnreadComment,
    empty_rung,
    write_legacy_encodings,
    write_unread_comments,
)
from clicknick.live import rung_commands
from clicknick.live.dispatch import DispatchContext, dispatch
from clicknick.services.analysis_service import AnalysisStatus
from clicknick.services.project_workspace import record_generated_plc_source
from clicknick.services.rung_diff import compare_rungs, difference_reasons, load_bundle
from clicknick.services.scr_watcher import SCR_QUIET_CHECKS, ScrWatcher

NO_RECORD = "Nothing staged in this session."
JUST_SAVED = "CLICK just saved. Try again in a few seconds."
UNREADABLE = "ClickNick cannot read CLICK's saved files. Save in CLICK, then try again."
REAL_EXPORT_TO = rung_commands._export_to
SKIPPED_NOTE = "The list includes rungs you skipped or did not select."

Programs = dict[str, list[Rung | str]]


def _rung(coil: str, comment: str | None = None) -> Rung:
    return Rung(conditions=[["-"] * 31], instructions=[Coil(coil)], comment=comment)


def _math(formula: str) -> Rung:
    return Rung(conditions=[["-"] * 31], instructions=[Math(formula, "DS9")], comment=None)


def _write(root: Path, programs: Programs) -> None:
    """Write *programs* to *root*, in place of what it holds."""
    shutil.rmtree(root, ignore_errors=True)
    for name, rungs in programs.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        write_csv(
            path, [_rung(rung) if isinstance(rung, str) else rung for rung in rungs], index=True
        )


class _Workspace:
    """A connected session and its workspace, with a fake export and a fake CLICK."""

    def __init__(self, project: Path) -> None:
        self.project = project
        self.click: Programs = {"main.csv": ["Y001", "Y002"], "subroutines/Fill.csv": ["Y003"]}
        self.proposal: Programs = dict(self.click)
        _write(project / "csv", self.click)
        source = project / "src" / "plc"
        (source / "subroutines").mkdir(parents=True)
        (source / "main.py").write_text("main\n", encoding="utf-8")
        for stem, title in (("fill", "Fill"), ("rinse_cycle", "Rinse Cycle")):
            (source / "subroutines" / f"{stem}.py").write_text(
                f'@subroutine("{title}")\ndef {stem}(): ...\n', encoding="utf-8"
            )
        self.analysis = SimpleNamespace(
            status=AnalysisStatus.READY,
            project_dir=project,
            project_is_current=True,
            generation=1,
            error=None,
            is_available=True,
        )
        self.session = self.new_session()
        self.ctx = DispatchContext(
            store=SimpleNamespace(get_dirty_keys=set),  # type: ignore[arg-type]
            analysis=self.analysis,
            get_session=lambda: self.session,
            show_proposal=Mock(),
            record_staged_rungs=Mock(),
        )

    def new_session(self) -> ConnectionSession:
        session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"), has_database=True)
        session.analysis = self.analysis  # type: ignore[assignment]
        return session

    def export(self, project: Path) -> Path:
        _write(project / "csv_output", self.proposal)
        return project / "csv_output"

    def export_to(self, _project: Path, folder: Path) -> Path:
        return self.export(folder)

    def apply(self, main: list[Rung | str] | None = None, command: str = "rung apply") -> str:
        """Run *command*, with *main* as the proposed main program if it is given."""
        if main is not None:
            self.proposal["main.csv"] = main
        return dispatch(self.ctx, command)

    def save(self, main: list[Rung | str] | None = None, **others: list[Rung | str]) -> None:
        """Save these programs in CLICK, and do what the build after the save does."""
        if main is not None:
            self.click["main.csv"] = main
        self.click.update({f"subroutines/{name}.csv": rungs for name, rungs in others.items()})
        _write(self.project / "csv", self.click)
        shutil.rmtree(self.project / "csv_output", ignore_errors=True)
        record_generated_plc_source(self.project)
        self.session._save_count += 1

    def fails(self) -> str:
        """Run ``rung verify``, which must fail, and return what it says."""
        with pytest.raises(ValueError) as raised:
            dispatch(self.ctx, "rung verify")
        return str(raised.value)

    def verify(self) -> str:
        return dispatch(self.ctx, "rung verify")

    def edit(self) -> None:
        """Change src/plc, so that it is no longer what ClickNick generated."""
        main = self.project / "src" / "plc" / "main.py"
        main.write_text(main.read_text(encoding="utf-8") + "edit\n", encoding="utf-8")


@pytest.fixture
def ws(tmp_path: Path, monkeypatch) -> _Workspace:
    workspace = _Workspace(tmp_path)
    monkeypatch.setattr(rung_commands, "_run_export", workspace.export)
    monkeypatch.setattr(rung_commands, "_export_to", workspace.export_to)
    monkeypatch.setattr(rung_commands, "_now", lambda: datetime(2026, 1, 2, 14, 5))
    return workspace


ADDED: list[Rung | str] = ["Y001", "Y005", "Y002"]
ADDED_TWO: list[Rung | str] = ["Y001", "Y005", "Y002", "Y006"]


# -- verify ------------------------------------------------------------------


def test_verify_counts_the_staged_rungs_that_a_save_holds(ws) -> None:
    ws.apply(ADDED_TWO)
    ws.save(ADDED_TWO)
    assert ws.verify().startswith("2 of 2 staged rungs are in CLICK (rung apply 14:05).")


def test_verify_reply_ends_with_the_status_footer(ws) -> None:
    ws.apply(ADDED)
    ws.save(ADDED)
    ws.ctx.staged_rungs = 0
    reply = ws.verify()
    assert reply.startswith("1 of 1 staged rung is in CLICK (rung apply 14:05).\n[")


def test_a_skipped_rung_is_missing(ws) -> None:
    ws.apply(ADDED_TWO)
    ws.save(ADDED)
    assert ws.fails() == (
        "1 of 2 staged rungs are in CLICK (rung apply 14:05).\n"
        "missing:\n"
        "  main R4: out(Y006)\n"
        f"{SKIPPED_NOTE}"
    )


def test_a_rung_that_apply_did_not_select_is_missing(ws) -> None:
    ws.apply(ADDED_TWO, "rung apply main --select r2")
    ws.save(ADDED)
    text = ws.fails()
    assert text.startswith("1 of 2 staged rungs")
    assert SKIPPED_NOTE in text


def test_an_old_rung_that_stays_is_still_in_click(ws) -> None:
    ws.apply(["Y005", "Y002"])
    ws.save(["Y005", "Y001", "Y002"])
    assert ws.fails() == (
        "1 of 1 staged rung is in CLICK (rung apply 14:05).\nCLICK still has:\n  main R2: out(Y001)"
    )


def test_verify_before_a_save_says_so(ws) -> None:
    ws.apply(ADDED)
    assert ws.fails() == "ClickNick has seen no CLICK save since rung apply at 14:05."


def test_a_save_while_review_changes_opens_counts(ws) -> None:
    ws.ctx.show_proposal.side_effect = lambda *_args: ws.save(ADDED)
    ws.apply(ADDED)
    assert ws.verify().startswith("1 of 1")


def _watch(ws, tmp_path: Path) -> ScrWatcher:
    """Give the session a ScrWatcher on a folder that holds one Scr*.tmp file."""
    folder = tmp_path / "click"
    folder.mkdir()
    (folder / "Scr1.tmp").write_text("first", encoding="utf-8")
    watcher = ScrWatcher(folder, lambda: ws.save(["Y001", "Y002"]))
    watcher._active = True
    watcher._tk_root = Mock()
    ws.session.scr_watcher = watcher
    return watcher


def test_verify_refuses_a_save_that_the_watcher_has_not_polled_yet(ws, tmp_path) -> None:
    watcher = _watch(ws, tmp_path)
    ws.apply(ADDED)
    ws.save(ADDED)
    assert ws.verify().startswith("1 of 1")

    (watcher.folder / "Scr1.tmp").write_text("without the rung", encoding="utf-8")

    assert ws.fails() == JUST_SAVED


def test_verify_refuses_a_save_that_the_watcher_saw_and_waits_on(ws, tmp_path) -> None:
    watcher = _watch(ws, tmp_path)
    ws.apply(ADDED)
    ws.save(ADDED)
    (watcher.folder / "Scr1.tmp").write_text("without the rung", encoding="utf-8")

    for _ in range(SCR_QUIET_CHECKS):
        watcher._check()
        assert ws.fails() == JUST_SAVED
    watcher._check()

    assert ws.fails().startswith("0 of 1 staged rung is in CLICK")


def test_verify_refuses_a_first_save_that_the_watcher_has_not_polled_yet(ws, tmp_path) -> None:
    watcher = _watch(ws, tmp_path)
    ws.apply(ADDED)
    (watcher.folder / "Scr1.tmp").write_text("with the rung", encoding="utf-8")
    assert ws.fails() == JUST_SAVED


def test_verify_refuses_while_clicks_files_cannot_be_listed(ws, tmp_path, monkeypatch) -> None:
    watcher = _watch(ws, tmp_path)
    ws.apply(ADDED)
    ws.save(ADDED)
    monkeypatch.setattr(watcher, "_snapshot", Mock(side_effect=OSError))
    assert ws.fails() == UNREADABLE


def test_verify_refuses_while_clicks_files_are_gone(ws, tmp_path) -> None:
    watcher = _watch(ws, tmp_path)
    ws.apply(ADDED)
    (watcher.folder / "Scr1.tmp").write_text("with the rung", encoding="utf-8")
    for _ in range(SCR_QUIET_CHECKS + 1):
        watcher._check()
    for path in watcher.folder.glob("Scr*.tmp"):
        path.unlink()
    for _ in range(SCR_QUIET_CHECKS + 1):
        watcher._check()
    assert ws.fails() == UNREADABLE


def test_an_export_that_hangs_names_the_script_and_the_limit(tmp_path, monkeypatch) -> None:
    import subprocess

    from clicknick.live import rung_commands

    monkeypatch.setattr(
        subprocess, "run", Mock(side_effect=subprocess.TimeoutExpired(["python"], 60))
    )
    with pytest.raises(ValueError) as error:
        rung_commands._run_script(tmp_path, tmp_path / "project_to_csv.py")
    assert str(error.value) == "project_to_csv.py did not finish in 60 seconds."


def test_verify_with_nothing_staged(ws) -> None:
    record_generated_plc_source(ws.project)
    assert ws.fails() == NO_RECORD
    ws.edit()
    assert ws.fails() == f"{NO_RECORD} Run rung apply first."


@pytest.mark.parametrize("rung", [1, None, 99])
def test_an_unread_comment_in_an_untouched_program_is_only_a_note(ws, rung) -> None:
    ws.apply(ADDED)
    ws.save(ADDED)
    write_unread_comments(ws.project / "csv", [UnreadComment("subroutines/Fill.csv", "Fill", rung)])
    text = ws.verify()
    assert text.startswith("1 of 1 staged rung is in CLICK")
    assert "NOTE: Fill: ClickNick cannot read " in text
    assert "cannot tell:" not in text


def test_an_edit_in_an_untouched_program_with_an_unread_comment_fails(ws) -> None:
    ws.apply(ADDED)
    ws.save(ADDED, Fill=["Y008"])
    write_unread_comments(ws.project / "csv", [UnreadComment("subroutines/Fill.csv", "Fill", 1)])
    text = ws.fails()
    assert "cannot tell:\n  Fill R1: out(Y003)\n" in text
    assert "NOTE: Fill: ClickNick cannot read the comment of CLICK's R1" in text


@pytest.mark.parametrize("now", [["Y001"], ["Y001", "Y002"]])
def test_an_unread_comment_fails_in_a_program_that_only_loses_rungs(ws, now) -> None:
    ws.apply(["Y001"])
    ws.save(now)
    write_unread_comments(ws.project / "csv", [UnreadComment("main.csv", "Main Program", 1)])
    assert "cannot tell:\n  main: ClickNick cannot read the comment" in ws.fails()


def test_an_unread_comment_fails_in_a_program_that_was_new_to_click(ws) -> None:
    ws.proposal["subroutines/Rinse Cycle.csv"] = ["Y006"]
    ws.apply()
    ws.save(**{"Rinse Cycle": ["Y006"]})
    item = UnreadComment("subroutines/Rinse Cycle.csv", "Rinse Cycle", 1)
    write_unread_comments(ws.project / "csv", [item])
    assert ws.fails().startswith("0 of 1")


def test_an_unreadable_rung_in_an_untouched_program_fails(ws) -> None:
    ws.apply(ADDED)
    ws.save(ADDED)
    item = LegacyEncoding("subroutines/Fill.csv", "Fill", 1, "", "", "", unreadable=True)
    write_legacy_encodings(ws.project / "csv", [item])
    assert "cannot tell:\n  Fill: ClickNick cannot read CLICK's R1" in ws.fails()


def test_an_apply_that_changes_nothing_keeps_the_record(ws) -> None:
    ws.apply(ADDED)
    record = ws.session.staged_export
    ws.save(ADDED)
    ws.edit()
    ws.proposal = dict(ws.click)
    ws.apply()
    assert record is not None
    assert ws.session.staged_export is record


def test_an_apply_that_only_deletes_rungs_replaces_the_record(ws) -> None:
    ws.apply(ADDED)
    record = ws.session.staged_export
    ws.apply(["Y001"])
    assert ws.session.staged_export is not record


def test_another_project_has_no_record(ws) -> None:
    ws.apply(ADDED)
    ws.session = ws.new_session()
    assert ws.fails().startswith(NO_RECORD)


def test_verify_with_no_window_connected(ws) -> None:
    ws.session = None
    assert "Connect to a CLICK window first" in ws.fails()


def test_verify_takes_no_arguments(ws) -> None:
    with pytest.raises(ValueError, match="usage: rung verify"):
        dispatch(ws.ctx, "rung verify main")


def test_the_newest_apply_replaces_the_record(ws) -> None:
    ws.apply(ADDED_TWO)
    ws.save(ADDED)
    ws.edit()
    ws.apply()
    ws.save(ADDED_TWO)
    assert ws.verify().startswith("1 of 1 staged rung is in CLICK")


def test_a_failed_export_keeps_the_record(ws, monkeypatch) -> None:
    ws.apply(ADDED)
    record = ws.session.staged_export
    monkeypatch.setattr(rung_commands, "_run_export", Mock(side_effect=ValueError("broken")))
    with pytest.raises(ValueError, match="broken"):
        ws.apply()
    assert record is not None
    assert ws.session.staged_export is record


def test_an_apply_that_fails_after_the_comparison_keeps_the_record(ws) -> None:
    ws.apply(ADDED)
    record = ws.session.staged_export
    with pytest.raises(ValueError, match="rinse_cycle was not exported"):
        ws.apply(ADDED_TWO, "rung apply rinse_cycle")
    assert record is not None
    assert ws.session.staged_export is record


def test_an_apply_with_unmodified_source_keeps_the_record(ws) -> None:
    ws.apply(ADDED)
    record = ws.session.staged_export
    ws.save(ADDED)
    ws.proposal = dict(ws.click)
    ws.apply()
    assert record is not None
    assert ws.session.staged_export is record
    assert ws.verify().startswith("1 of 1")


def test_verify_during_a_build_is_busy(ws) -> None:
    ws.apply(ADDED)
    ws.save()
    ws.analysis.status = AnalysisStatus.BUILDING
    assert "Try again when it finishes." in ws.fails()


def test_verify_after_a_failed_build_never_reads_the_old_save(ws) -> None:
    ws.apply(ADDED)
    ws.save(ADDED)
    ws.analysis.status = AnalysisStatus.FAILED
    ws.analysis.project_is_current = False
    assert ws.fails() == ("Could not build the workspace. Help > About CLICK Project shows why.")


def test_a_new_subroutine_that_click_lacks_is_all_missing(ws) -> None:
    ws.proposal["subroutines/Rinse Cycle.csv"] = ["Y006", "Y007"]
    ws.apply()
    ws.save()
    text = ws.fails()
    assert text.startswith("0 of 2 staged rungs are in CLICK")
    assert "  Rinse Cycle R1: out(Y006)\n  Rinse Cycle R2: out(Y007)" in text


def test_a_new_subroutine_with_no_rungs_that_click_lacks_fails(ws) -> None:
    ws.proposal["subroutines/Rinse Cycle.csv"] = []
    ws.apply(ADDED)
    ws.save(ADDED)
    assert "Rinse Cycle: CLICK does not have this program" in ws.fails()


def test_a_program_only_in_click_is_listed_and_changes_nothing_else(ws) -> None:
    del ws.proposal["subroutines/Fill.csv"]
    ws.apply(ADDED)
    ws.save(ADDED, Extra=["Y009"])
    text = ws.verify()
    assert text.startswith("1 of 1 staged rung is in CLICK")
    assert "only in CLICK: Extra (not there at rung apply), Fill" in text


def test_an_edit_in_a_program_that_apply_did_not_change_fails(ws) -> None:
    ws.apply(ADDED)
    ws.save(ADDED, Fill=["Y008"])
    text = ws.fails()
    assert text.startswith("1 of 1 staged rung is in CLICK")
    assert "missing:\n  Fill R1: out(Y003)\n" in text
    assert "CLICK still has:\n  Fill R1: out(Y008)" in text


def test_a_staged_delete_alone(ws) -> None:
    ws.apply(["Y001"])
    ws.save(["Y001", "Y002"])
    assert ws.fails() == (
        "rung apply 14:05 staged no rungs to paste.\nCLICK still has:\n  main R2: out(Y002)"
    )
    ws.save(["Y001"])
    assert ws.verify().startswith("rung apply 14:05 staged no rungs to paste.")


@pytest.mark.parametrize("rung", [2, None, 99])
def test_an_unreadable_click_rung_never_counts(ws, rung) -> None:
    ws.apply(ADDED)
    ws.save(ADDED)
    item = LegacyEncoding("main.csv", "Main Program", rung, "", "", "", unreadable=True)
    write_legacy_encodings(ws.project / "csv", [item])
    text = ws.fails()
    assert text.startswith("0 of 1 staged rung is in CLICK")
    assert "cannot tell:" in text
    assert "  main R2: out(Y005)" in text
    assert "missing:" not in text


@pytest.mark.parametrize("rung", [2, None, 99])
def test_a_rung_whose_comment_is_unread_never_counts(ws, rung) -> None:
    ws.apply(ADDED)
    ws.save(ADDED)
    write_unread_comments(ws.project / "csv", [UnreadComment("main.csv", "Main Program", rung)])
    text = ws.fails()
    assert text.startswith("0 of 1 staged rung is in CLICK")
    assert "cannot tell:" in text
    assert "missing:" not in text


@pytest.mark.parametrize("record", [LEGACY_ENCODINGS_FILE, UNREAD_COMMENTS_FILE])
@pytest.mark.parametrize("content", [b"{broken", b"{}", b'[{"file": 1}]', b"\xff"])
def test_nothing_counts_if_the_list_of_unreadable_rungs_is_damaged(ws, record, content) -> None:
    ws.apply(ADDED)
    ws.save(ADDED)
    (ws.project / "csv" / record).write_bytes(content)
    text = ws.fails()
    assert text.startswith("0 of 1 staged rung is in CLICK")
    assert "cannot tell:" in text


def test_a_stand_in_rung_never_counts_even_if_no_list_names_it(ws) -> None:
    stand_in = empty_rung(STAND_IN_COMMENT)
    ws.apply(["Y001", stand_in, "Y002"])
    ws.save(["Y001", stand_in, "Y002"])
    text = ws.fails()
    assert text.startswith("0 of 1 staged rung is in CLICK")
    assert "cannot tell:" in text


def test_a_click_copy_that_cannot_be_read_counts_for_nothing(ws) -> None:
    ws.apply(ADDED)
    ws.save(ADDED)
    (ws.project / "csv" / "main.csv").write_text("not a ladder", encoding="utf-8")
    text = ws.fails()
    assert text.startswith("0 of 1 staged rung is in CLICK")
    assert "cannot tell:" in text


def test_a_rung_in_an_old_encoding_is_missing(ws) -> None:
    ws.apply(ADDED)
    ws.save(ADDED)
    item = LegacyEncoding("main.csv", "Main Program", 2, "Math", "H7", "It runs as 7.")
    write_legacy_encodings(ws.project / "csv", [item])
    text = ws.fails()
    assert text.startswith("0 of 1 staged rung is in CLICK")
    assert "missing:\n  main R2: out(Y005)" in text
    assert "CLICK still has:\n  main R2: out(Y005)" in text


def test_an_exported_csv_that_cannot_be_read_is_not_counted(ws, monkeypatch) -> None:
    def _export(project: Path) -> Path:
        output = ws.export(project)
        (output / "subroutines" / "Fill.csv").write_text("not a ladder", encoding="utf-8")
        return output

    monkeypatch.setattr(rung_commands, "_run_export", _export)
    ws.apply(ADDED)
    ws.save(ADDED)
    text = ws.fails()
    assert text.startswith(
        "1 of 1 staged rung that ClickNick could read is in CLICK (rung apply 14:05).\n"
        "cannot tell:\n  Fill: ClickNick could not read the exported CSV: "
    )


# -- diff --------------------------------------------------------------------


def test_diff_shows_each_difference_and_why_and_opens_nothing(ws) -> None:
    ws.proposal["main.csv"] = ["Y001", _rung("Y002", "Added"), "Y005"]
    reply = dispatch(ws.ctx, "rung diff")

    assert "--- CLICK/main.csv\n+++ workspace/main.csv\n" in reply
    assert "+R3  out(Y005)" in reply
    assert "why main differs:\n  R2..3: logic" in reply
    ws.ctx.show_proposal.assert_not_called()
    ws.ctx.record_staged_rungs.assert_not_called()
    assert ws.session.staged_export is None


def test_diff_of_one_file_leaves_the_others_out(ws) -> None:
    ws.proposal = {"main.csv": ["Y001"], "subroutines/Fill.csv": ["Y004"]}
    reply = dispatch(ws.ctx, "rung diff fill")
    assert "CLICK/subroutines/Fill.csv" in reply
    assert "CLICK/main.csv" not in reply


def test_diff_of_a_file_the_export_left_out_is_an_error(ws) -> None:
    with pytest.raises(ValueError, match="rinse_cycle was not exported"):
        dispatch(ws.ctx, "rung diff rinse_cycle")


@pytest.mark.parametrize("command", ["rung diff main fill", "rung diff --select"])
def test_diff_takes_no_flags(ws, command) -> None:
    with pytest.raises(ValueError, match="usage: rung diff"):
        dispatch(ws.ctx, command)


def test_diff_lists_programs_that_only_one_side_has(ws) -> None:
    ws.proposal = {"main.csv": ["Y001", "Y002"], "subroutines/Rinse Cycle.csv": ["Y006"]}
    reply = dispatch(ws.ctx, "rung diff")
    assert "only in CLICK: Fill" in reply
    assert "Rinse Cycle is not in CLICK yet." in reply


def test_diff_with_no_difference(ws) -> None:
    assert dispatch(ws.ctx, "rung diff").startswith("(no changes)")


def test_diff_names_what_rung_apply_ignores(ws) -> None:
    ws.save([_rung("Y001", "Note"), _math("DS1 + DS2 * 3")])
    ws.edit()
    ws.proposal["main.csv"] = [_rung("Y001", "Note "), _math("DS1 + ( DS2 * 3 )")]
    reply = dispatch(ws.ctx, "rung diff main")
    assert reply.startswith("(no changes)\n")
    assert "main R1: comment spacing only (rung apply ignores this)" in reply
    assert "main R2: brackets or hex zeros only (rung apply ignores this)" in reply


def test_diff_of_unmodified_source_runs_no_export(ws, monkeypatch) -> None:
    record_generated_plc_source(ws.project)
    monkeypatch.setattr(rung_commands, "_export_to", Mock(side_effect=AssertionError))
    assert dispatch(ws.ctx, "rung diff").startswith(
        "src/plc is what ClickNick generated from CLICK's last save, so there is nothing to "
        "compare. To check staged rungs after a save, use rung verify."
    )


def test_diff_after_a_failed_build_never_reads_the_old_save(ws) -> None:
    ws.analysis.status = AnalysisStatus.FAILED
    ws.analysis.project_is_current = False
    with pytest.raises(ValueError, match="Could not build the workspace"):
        dispatch(ws.ctx, "rung diff")


_SCRIPT = """\
import sys
from pathlib import Path

from laddercodec import Coil, Rung, write_csv

from plc.main import COILS

out = Path(__file__).parent / "csv_output"
out.mkdir(exist_ok=True)
rungs = [Rung(conditions=[["-"] * 31], instructions=[Coil(coil)], comment=None) for coil in COILS]
write_csv(out / "main.csv", rungs, index=True)
(out / "rung_sources.json").write_text("{}", encoding="utf-8")
if "FAIL" in COILS:
    sys.exit("broken")
"""


def _bytes_in(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize("fails", [False, True])
def test_diff_leaves_the_folder_of_an_open_review_changes_window_alone(
    ws, monkeypatch, fails
) -> None:
    """Restart reads the folder again, and must find the rungs that rung apply staged."""
    ws.apply(ADDED)
    folder = ws.project / "csv_output"
    (folder / "rung_sources.json").write_text("staged", encoding="utf-8")
    staged = _bytes_in(folder)
    shown = [program.rungs for program in load_bundle(folder)]
    monkeypatch.setattr(rung_commands, "_export_to", REAL_EXPORT_TO)
    (ws.project / "project_to_csv.py").write_text(_SCRIPT, encoding="utf-8")
    coils = ["Y001", "FAIL"] if fails else ["Y001", "Y007"]
    (ws.project / "src" / "plc" / "main.py").write_text(f"COILS = {coils}\n", encoding="utf-8")

    if fails:
        with pytest.raises(ValueError):
            dispatch(ws.ctx, "rung diff")
    else:
        assert "Y007" in dispatch(ws.ctx, "rung diff")

    assert _bytes_in(folder) == staged
    assert [program.rungs for program in load_bundle(folder)] == shown


def test_diff_creates_no_csv_output_folder(ws, monkeypatch) -> None:
    monkeypatch.setattr(rung_commands, "_export_to", REAL_EXPORT_TO)
    (ws.project / "project_to_csv.py").write_text(_SCRIPT, encoding="utf-8")
    main = ws.project / "src" / "plc" / "main.py"
    main.write_text("COILS = ['Y001', 'Y007']\n", encoding="utf-8")
    dispatch(ws.ctx, "rung diff")
    assert not (ws.project / "csv_output").exists()


def test_a_failed_diff_names_the_workspaces_own_script(ws, monkeypatch) -> None:
    monkeypatch.setattr(rung_commands, "_export_to", REAL_EXPORT_TO)
    script = ws.project / "project_to_csv.py"
    script.write_text("raise RuntimeError('broken')\n", encoding="utf-8")
    with pytest.raises(ValueError, match="broken") as raised:
        dispatch(ws.ctx, "rung diff")
    assert str(script) in str(raised.value)


def test_diff_names_a_comment_that_clicknick_could_not_read(ws) -> None:
    ws.proposal["main.csv"] = ["Y001", "Y002", "Y005"]
    write_unread_comments(ws.project / "csv", [UnreadComment("main.csv", "Main Program", 1)])
    reply = dispatch(ws.ctx, "rung diff")
    assert "cannot tell: ClickNick could not read the comment of CLICK's R1 in main" in reply


def test_diff_names_an_exported_csv_that_cannot_be_read(ws, monkeypatch) -> None:
    def _export(_project: Path, folder: Path) -> Path:
        output = ws.export(folder)
        (output / "subroutines" / "Fill.csv").write_text("not a ladder", encoding="utf-8")
        return output

    monkeypatch.setattr(rung_commands, "_export_to", _export)
    reply = dispatch(ws.ctx, "rung diff")
    assert reply.startswith("Fill: ClickNick could not read the exported CSV: ")


@pytest.mark.parametrize(
    "before, after, reason",
    [
        ([_rung("Y001", "Old")], [_rung("Y001", "New")], "R1: comment only"),
        ([_rung("Y001", "Note")], [_rung("Y001", "Note ")], "R1: comment spacing only"),
        ([_rung("Y001")], [_rung("Y002")], "R1: logic"),
        ([_rung("Y001", "Old")], [_rung("Y002", "New")], "R1: logic"),
        ([_rung("Y001"), _rung("Y002")], [_rung("Y001")], "CLICK's R2: logic"),
        ([_rung("Y001")], [_rung("Y001"), _rung("Y002")], "R2: logic"),
    ],
)
def test_the_reason_of_a_difference(before, after, reason) -> None:
    assert difference_reasons(compare_rungs(before, after)) == (reason,)


@pytest.mark.parametrize(
    "unreadable, reason", [(False, "old encoding in CLICK"), (True, "unreadable in CLICK")]
)
def test_the_reason_of_a_rung_that_must_be_pasted_again(unreadable, reason) -> None:
    item = LegacyEncoding("main.csv", "Main Program", 1, "", "", "", unreadable=unreadable)
    change = compare_rungs([_rung("Y001")], [_rung("Y001")], [item])
    assert difference_reasons(change) == (f"R1: {reason}",)
