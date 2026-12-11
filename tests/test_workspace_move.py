"""Move or Rename a workspace, and Use Another Workspace, in Workspace setup."""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from clicknick.connection_session import ClickConnection, ConnectionSession
from clicknick.services import workspace_mirror
from clicknick.services.analysis_service import AnalysisService
from clicknick.services.project_workspace import WorkspaceBusyError, workspace_writing
from clicknick.services.unreadable_file import UnreadableFileError
from clicknick.services.workspace_mirror import (
    ProjectWorkspaceConfig,
    WorkspaceLostError,
    WorkspaceMoveError,
    WorkspacePairing,
    check_folder_name,
    default_locator_path,
    move_workspace,
    pair_workspace,
    remember_project_sidecar,
    save_project_workspace_config,
    sidecar_path_for,
)
from clicknick.views.move_workspace_dialog import MoveWorkspaceDialog
from clicknick.views.workspace_setup_window import SetupActions, SetupView, WorkspaceSetupWindow
from clicknick.workspace_controller import WorkspaceController


def _workspace(folder: Path, plc_name: str = "Prewash1") -> ProjectWorkspaceConfig:
    """Make a workspace for *plc_name* in *folder*, with a git repo, and record it in the locator."""
    (folder / "src" / "plc").mkdir(parents=True)
    (folder / "src" / "plc" / "main.py").write_text("# edited\n", encoding="utf-8")
    objects = folder / ".git" / "objects" / "ab"
    objects.mkdir(parents=True)
    blob = objects / "cdef"
    blob.write_bytes(b"blob")
    # Git makes its objects read only.
    os.chmod(blob, stat.S_IREAD)
    config = ProjectWorkspaceConfig(plc_name, folder, ("Prewash.ckp",))
    remember_project_sidecar(save_project_workspace_config(config), preferred_for=plc_name)
    return workspace_mirror.load_project_workspace_config(sidecar_path_for(folder))


def _locator() -> dict:
    return json.loads(default_locator_path().read_text(encoding="utf-8"))


def _cross_drive(source: Path, target: Path):
    """Return a rename that refuses to move *source* to *target*, as Windows does across drives."""

    def rename(src, dst) -> None:
        if Path(src) == source and Path(dst) == target:
            raise OSError(errno.EXDEV, "The system cannot move the file to a different disk drive")
        os.rename(src, dst)

    return rename


@pytest.fixture
def plant(tmp_path: Path) -> SimpleNamespace:
    """A PLC's workspace, "Prewash1 Workspace", and another PLC's workspace, both recorded."""
    old = tmp_path / "Plants" / "Prewash1 Workspace"
    config = _workspace(old)
    other = _workspace(tmp_path / "Plants" / "Rinse", "Rinse")
    return SimpleNamespace(root=tmp_path, old=old, config=config, other=other)


# -- The move on disk and in the locator --------------------------------------------


def test_a_rename_moves_the_whole_folder_and_keeps_the_plc_paired(plant) -> None:
    target = plant.old.parent / "Prewash1"
    before = _locator()

    moved = move_workspace(plant.config, target)

    assert moved.leftover is None
    assert moved.config.workspace_path == target
    assert moved.config.project_files == ("Prewash.ckp",)
    assert not plant.old.exists()
    assert (target / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "# edited\n"
    assert (target / ".git" / "objects" / "ab" / "cdef").read_bytes() == b"blob"
    after = _locator()
    new_sidecar = str(sidecar_path_for(target))
    old_sidecar = str(sidecar_path_for(plant.old))
    assert new_sidecar in after["sidecars"] and old_sidecar not in after["sidecars"]
    assert after["preferred"]["prewash1"] == new_sidecar
    assert after["plc_names"][new_sidecar] == "Prewash1"
    assert old_sidecar not in after["plc_names"]
    # The other PLC's workspace is untouched.
    rinse = str(plant.other.sidecar_path)
    assert after["preferred"]["rinse"] == before["preferred"]["rinse"] == rinse
    assert after["plc_names"][rinse] == "Rinse"
    pairing = pair_workspace("Prewash1", "Prewash.ckp")
    assert pairing.config == moved.config
    assert pairing.matches == (moved.config,)


def test_a_move_into_an_empty_folder_on_another_path(plant) -> None:
    target = plant.root / "Elsewhere" / "Prewash1"
    target.mkdir(parents=True)

    moved = move_workspace(plant.config, target)

    assert (target / ".clicknick.toml").is_file()
    assert not plant.old.exists()
    assert pair_workspace("Prewash1", "Prewash.ckp").config == moved.config


def test_a_change_of_case_only_renames_the_folder(plant) -> None:
    target = plant.old.parent / "PREWASH1 Workspace"

    moved = move_workspace(plant.config, target)

    assert [path.name for path in plant.old.parent.iterdir()] == ["PREWASH1 Workspace", "Rinse"]
    assert moved.config.workspace_path == target
    assert str(sidecar_path_for(target)) in _locator()["sidecars"]


@pytest.mark.parametrize(
    ("target", "message"),
    [
        (lambda old: old.parent / "Rinse", "already holds files"),
        (lambda old: old / "Inside", "not inside the workspace"),
        (lambda old: old, "already"),
        (lambda old: old.parent / "Bad:Name", "cannot be a folder name"),
        (lambda old: old.parent / "CON", "for a device"),
    ],
    ids=["holds-files", "inside", "same", "bad-character", "device"],
)
def test_a_folder_that_cannot_take_the_workspace_is_refused_before_anything_moves(
    plant, target, message
) -> None:
    before = _locator()

    with pytest.raises(ValueError, match=message):
        move_workspace(plant.config, target(plant.old))

    assert (plant.old / ".clicknick.toml").is_file()
    assert _locator() == before


def test_a_file_open_in_another_program_refuses_the_move(plant) -> None:
    before = _locator()

    def rename(_src, _dst) -> None:
        raise PermissionError(13, "The process cannot access the file")

    with pytest.raises(WorkspaceMoveError, match="open in another program"):
        move_workspace(plant.config, plant.old.parent / "Prewash1", rename=rename)

    assert (plant.old / ".clicknick.toml").is_file()
    assert not (plant.old.parent / "Prewash1").exists()
    assert _locator() == before


def test_an_empty_target_stays_after_a_refused_rename(plant) -> None:
    target = plant.root / "Empty"
    target.mkdir()

    def rename(_src, _dst) -> None:
        raise PermissionError(13, "The process cannot access the file")

    with pytest.raises(WorkspaceMoveError):
        move_workspace(plant.config, target, rename=rename)

    assert target.is_dir()


def test_a_build_that_holds_the_workspace_refuses_the_move(plant) -> None:
    import threading

    held, release = threading.Event(), threading.Event()

    def build() -> None:
        with workspace_writing(plant.old):
            held.set()
            release.wait()

    thread = threading.Thread(target=build)
    thread.start()
    held.wait()
    try:
        with pytest.raises(WorkspaceBusyError):
            move_workspace(plant.config, plant.old.parent / "Prewash1")
    finally:
        release.set()
        thread.join()
    assert (plant.old / ".clicknick.toml").is_file()


def test_a_locator_that_cannot_be_read_refuses_the_move(plant) -> None:
    default_locator_path().write_text("{", encoding="utf-8")

    with pytest.raises(UnreadableFileError):
        move_workspace(plant.config, plant.old.parent / "Prewash1")

    assert (plant.old / ".clicknick.toml").is_file()
    assert default_locator_path().read_text(encoding="utf-8") == "{"


def test_a_locator_that_cannot_be_written_puts_the_folder_back(plant, monkeypatch) -> None:
    before = _locator()
    monkeypatch.setattr(
        workspace_mirror, "_write_locator", MagicMock(side_effect=PermissionError("locked"))
    )

    with pytest.raises(WorkspaceMoveError, match="stays at"):
        move_workspace(plant.config, plant.old.parent / "Prewash1")

    assert (plant.old / "src" / "plc" / "main.py").is_file()
    assert not (plant.old.parent / "Prewash1").exists()
    assert _locator() == before


def test_an_empty_target_stays_after_a_locator_that_cannot_be_written(plant, monkeypatch) -> None:
    target = plant.root / "Empty"
    target.mkdir()
    monkeypatch.setattr(
        workspace_mirror, "_write_locator", MagicMock(side_effect=PermissionError("locked"))
    )

    with pytest.raises(WorkspaceMoveError):
        move_workspace(plant.config, target)

    assert target.is_dir() and not any(target.iterdir())
    assert (plant.old / ".clicknick.toml").is_file()


def test_a_folder_inside_another_workspace_is_refused(plant) -> None:
    before = _locator()
    target = plant.other.workspace_path / "csv_output" / "Prewash1"

    with pytest.raises(ValueError, match="inside the workspace at"):
        move_workspace(plant.config, target)

    assert (plant.old / ".clicknick.toml").is_file()
    assert not target.exists()
    assert _locator() == before


def test_a_folder_inside_a_workspace_that_the_locator_does_not_list_is_refused(plant) -> None:
    unlisted = plant.root / "Unlisted"
    unlisted.mkdir()
    save_project_workspace_config(ProjectWorkspaceConfig("Rinse2", unlisted))

    with pytest.raises(ValueError, match="inside the workspace at"):
        move_workspace(plant.config, unlisted / "Prewash1")

    assert (plant.old / ".clicknick.toml").is_file()


def test_a_folder_that_appears_during_the_move_is_reported_as_holding_files(plant) -> None:
    target = plant.old.parent / "Prewash1"

    def rename(_src, _dst) -> None:
        raise FileExistsError(errno.EEXIST, "Cannot create a file when that file already exists")

    with pytest.raises(WorkspaceMoveError, match="already holds files") as raised:
        move_workspace(plant.config, target, rename=rename)

    assert "open in another program" not in str(raised.value)
    assert (plant.old / ".clicknick.toml").is_file()


def test_a_folder_that_cannot_be_moved_back_is_reported_where_it_is(plant, monkeypatch) -> None:
    target = plant.old.parent / "Prewash1"
    monkeypatch.setattr(
        workspace_mirror, "_write_locator", MagicMock(side_effect=PermissionError("locked"))
    )

    def rename(src, dst) -> None:
        if Path(src) == target:
            raise PermissionError(13, "The process cannot access the file")
        os.rename(src, dst)

    with pytest.raises(WorkspaceLostError) as raised:
        move_workspace(plant.config, target, rename=rename)

    assert raised.value.workspace == target
    message = str(raised.value)
    assert f"The workspace is at {target}" in message
    assert f"Find Existing... in Workspace > View/Setup Workspace and pick {target}" in message
    assert (target / ".clicknick.toml").is_file()
    assert not plant.old.exists()


# -- Across drives -----------------------------------------------------------------


def test_across_drives_the_workspace_is_copied_checked_and_the_old_folder_deleted(plant) -> None:
    target = plant.root / "D" / "Prewash1"

    moved = move_workspace(plant.config, target, rename=_cross_drive(plant.old, target))

    assert moved.leftover is None
    assert not plant.old.exists()
    assert (target / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "# edited\n"
    assert (target / ".git" / "objects" / "ab" / "cdef").read_bytes() == b"blob"
    assert [path.name for path in target.parent.iterdir()] == ["Prewash1"]
    assert pair_workspace("Prewash1", "Prewash.ckp").config == moved.config


def test_across_drives_a_copy_that_fails_leaves_the_workspace_where_it_was(
    plant, monkeypatch
) -> None:
    target = plant.root / "D" / "Prewash1"
    before = _locator()
    real_copytree = shutil.copytree

    def copy(src, dst, **kwargs):
        if Path(src).name == "main.py":
            raise OSError(errno.ENOSPC, "There is not enough space on the disk")
        return shutil.copy2(src, dst, **kwargs)

    def copytree(src, dst, *args, **kwargs):
        if args:
            # copytree calls itself for each folder, with the copy function that it was given.
            return real_copytree(src, dst, *args, **kwargs)
        return real_copytree(src, dst, copy_function=copy, **kwargs)

    monkeypatch.setattr(shutil, "copytree", copytree)

    with pytest.raises(WorkspaceMoveError, match="stays at"):
        move_workspace(plant.config, target, rename=_cross_drive(plant.old, target))

    assert (plant.old / "src" / "plc" / "main.py").is_file()
    assert (plant.old / ".clicknick.toml").is_file()
    assert not target.exists()
    assert list(target.parent.iterdir()) == []
    assert _locator() == before


def test_across_drives_a_copy_that_differs_is_not_used(plant, monkeypatch) -> None:
    target = plant.root / "D" / "Prewash1"
    before = _locator()
    real_copytree = shutil.copytree

    def copytree(src, dst, *args, **kwargs):
        result = real_copytree(src, dst, *args, **kwargs)
        if Path(src) == plant.old:
            (Path(dst) / "src" / "plc" / "main.py").write_text("", encoding="utf-8")
        return result

    monkeypatch.setattr(shutil, "copytree", copytree)

    with pytest.raises(WorkspaceMoveError, match="not hold the same files"):
        move_workspace(plant.config, target, rename=_cross_drive(plant.old, target))

    assert (plant.old / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "# edited\n"
    assert not target.exists()
    assert _locator() == before


def test_across_drives_a_locator_that_cannot_be_written_deletes_the_copy(
    plant, monkeypatch
) -> None:
    target = plant.root / "D" / "Prewash1"
    before = _locator()
    monkeypatch.setattr(
        workspace_mirror, "_write_locator", MagicMock(side_effect=PermissionError("locked"))
    )

    with pytest.raises(WorkspaceMoveError, match="stays at"):
        move_workspace(plant.config, target, rename=_cross_drive(plant.old, target))

    assert (plant.old / ".clicknick.toml").is_file()
    assert not target.exists()
    assert _locator() == before


def test_across_drives_an_old_folder_that_cannot_be_deleted_is_reported(plant, monkeypatch) -> None:
    target = plant.root / "D" / "Prewash1"
    monkeypatch.setattr(
        workspace_mirror, "_delete_tree", MagicMock(side_effect=PermissionError("in use"))
    )

    moved = move_workspace(plant.config, target, rename=_cross_drive(plant.old, target))

    assert moved.leftover is not None and str(plant.old) in moved.leftover
    # The old folder is no longer a workspace, so the PLC has one workspace.
    assert not (plant.old / ".clicknick.toml").exists()
    assert pair_workspace("Prewash1", "Prewash.ckp").config == moved.config


def test_across_drives_an_old_clicknick_toml_that_cannot_be_deleted_is_reported(
    plant, monkeypatch
) -> None:
    target = plant.root / "D" / "Prewash1"
    old_sidecar = sidecar_path_for(plant.old)
    real_unlink = Path.unlink

    def unlink(path, missing_ok=False) -> None:
        if path == old_sidecar:
            raise PermissionError(13, "The process cannot access the file")
        real_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)

    moved = move_workspace(plant.config, target, rename=_cross_drive(plant.old, target))

    assert moved.leftover is not None
    assert f"Until you delete that file, ClickNick treats {plant.old} as a workspace" in (
        moved.leftover
    )


def test_across_drives_an_empty_target_stays_after_the_last_rename_fails(plant) -> None:
    target = plant.root / "D" / "Prewash1"
    target.mkdir(parents=True)

    def rename(src, dst) -> None:
        if Path(dst) == target:
            if Path(src) == plant.old:
                raise OSError(errno.EXDEV, "The system cannot move the file to a different drive")
            raise PermissionError(13, "The process cannot access the file")
        os.rename(src, dst)

    with pytest.raises(WorkspaceMoveError, match="stays at"):
        move_workspace(plant.config, target, rename=rename)

    assert target.is_dir() and not any(target.iterdir())
    assert [path.name for path in target.parent.iterdir()] == ["Prewash1"]
    assert (plant.old / ".clicknick.toml").is_file()


def test_across_drives_a_file_open_in_the_old_folder_refuses_before_the_copy(plant) -> None:
    target = plant.root / "D" / "Prewash1"

    def rename(src, dst) -> None:
        if Path(src) == plant.old:
            if Path(dst) == target:
                raise OSError(errno.EXDEV, "The system cannot move the file to a different drive")
            raise PermissionError(13, "The process cannot access the file")
        os.rename(src, dst)

    with pytest.raises(WorkspaceMoveError, match="open in another program"):
        move_workspace(plant.config, target, rename=rename)

    assert not target.exists()
    assert (plant.old / ".clicknick.toml").is_file()


@pytest.mark.parametrize("name", ["Prewash1", "Line 1 (old)", "a.b"])
def test_ordinary_folder_names_are_accepted(name: str) -> None:
    check_folder_name(name)


@pytest.mark.parametrize("name", ["", "  ", "a?", "a.", "a ", "nul", "COM1.txt", "a\tb"])
def test_names_that_windows_refuses_are_refused(name: str) -> None:
    with pytest.raises(ValueError):
        check_folder_name(name)


# -- The session and the controller ---------------------------------------------------


def _session(config: ProjectWorkspaceConfig) -> ConnectionSession:
    session = ConnectionSession(ClickConnection("1", 2, "Prewash.ckp"), has_database=True)
    session.pairing = WorkspacePairing(config, [config])
    session.analysis = AnalysisService()
    session.analysis._project_dir = config.workspace_path
    session.setup_window = MagicMock()
    # The tests never read a CLICK window's Project.ini.
    session.plc_name = lambda: config.plc_name
    return session


def _controller(session: ConnectionSession, *, review_open: bool = False):
    app = SimpleNamespace(
        root=MagicMock(),
        _session=session,
        _project_session=lambda: session,
        _update_status=MagicMock(),
        _request_ui_refresh=MagicMock(),
        _start_analysis_build=MagicMock(),
        _workspace_review_open=lambda: review_open,
        settings=MagicMock(workspace_home=None),
    )
    return app, WorkspaceController(app)


@pytest.fixture
def ask(monkeypatch):
    """Answer the Move or Rename window with the folders in ``ask.answers``, one per Move."""
    state = SimpleNamespace(answers=[], errors=[], name=None)

    def ask_where_to_move(_parent, _workspace, name, accept):
        state.name = name
        for target in state.answers:
            error = accept(target)
            state.errors.append(error)
            if error is None:
                return target
        return None

    monkeypatch.setattr(
        "clicknick.views.move_workspace_dialog.ask_where_to_move", ask_where_to_move
    )
    return state


def test_the_project_uses_the_moved_workspace_without_a_build(plant, ask, monkeypatch) -> None:
    session = _session(plant.config)
    app, workspace = _controller(session)
    target = plant.old.parent / "Prewash1"
    ask.answers = [target]
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)

    workspace._move_or_rename()

    assert ask.name == "Prewash1"
    assert ask.errors == [None]
    showerror.assert_not_called()
    assert session.pairing.config.workspace_path == target
    assert session.pairing.matches == (session.pairing.config,)
    assert session.analysis.project_dir == target
    assert workspace.display_dir() == target
    assert workspace._setup_view_state(session).workspace == target
    app._update_status.assert_called_once_with(f"Moved the workspace to {target}", "connected")
    app._request_ui_refresh.assert_called()


def test_a_failed_move_keeps_the_window_open_and_says_why(plant, ask) -> None:
    session = _session(plant.config)
    _app, workspace = _controller(session)
    ask.answers = [plant.old.parent / "Rinse", plant.old.parent / "Prewash1"]

    workspace._move_or_rename()

    assert "already holds files" in ask.errors[0]
    assert ask.errors[1] is None
    assert session.pairing.config.workspace_path == plant.old.parent / "Prewash1"


def test_an_old_folder_left_on_the_other_drive_is_reported_after_the_move(
    plant, ask, monkeypatch
) -> None:
    session = _session(plant.config)
    _app, workspace = _controller(session)
    ask.answers = [plant.old.parent / "Prewash1"]
    monkeypatch.setattr(
        "clicknick.services.workspace_mirror.move_workspace",
        MagicMock(
            return_value=workspace_mirror.MovedWorkspace(
                ProjectWorkspaceConfig("Prewash1", plant.old.parent / "Prewash1"),
                leftover="Delete it yourself.",
            )
        ),
    )
    showwarning = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showwarning", showwarning)

    workspace._move_or_rename()

    assert showwarning.call_args.args[1] == "Delete it yourself."
    assert session.pairing.config.workspace_path == plant.old.parent / "Prewash1"


def test_a_locator_that_cannot_be_read_keeps_the_window_open(plant, ask) -> None:
    session = _session(plant.config)
    _app, workspace = _controller(session)
    default_locator_path().write_text("{", encoding="utf-8")
    ask.answers = [plant.old.parent / "Prewash1"]

    workspace._move_or_rename()

    assert "ClickNick moved nothing. Repair or delete the file." in ask.errors[0]
    assert session.pairing.config == plant.config


def test_a_move_that_cannot_be_recorded_or_undone_drops_the_workspace(
    plant, ask, monkeypatch
) -> None:
    session = _session(plant.config)
    _app, workspace = _controller(session)
    target = plant.old.parent / "Prewash1"
    ask.answers = [target]
    monkeypatch.setattr(
        "clicknick.services.workspace_mirror.move_workspace",
        MagicMock(side_effect=WorkspaceLostError("Could not record it.", target)),
    )

    workspace._move_or_rename()

    assert ask.errors == ["Could not record it."]
    assert session.pairing.config is None
    assert session.workspace_dir is None
    view = workspace._setup_view_state(session)
    # Set up this PLC shows, and lists the folder among the known workspaces.
    assert view.workspace is None
    assert view.known == (str(target),)
    assert str(target) in view.note
    assert workspace.source_dir() == target


def test_a_move_after_the_project_changed_workspace_says_so(plant, tmp_path, monkeypatch) -> None:
    session = _session(plant.config)
    _app, workspace = _controller(session)
    other = _workspace(tmp_path / "Backup" / "Prewash1")
    target = plant.old.parent / "Prewash1"
    errors = []

    def ask_where_to_move(_parent, _workspace, _name, accept):
        session.pairing = WorkspacePairing(other, [plant.config, other])
        errors.append(accept(target))

    monkeypatch.setattr(
        "clicknick.views.move_workspace_dialog.ask_where_to_move", ask_where_to_move
    )

    workspace._move_or_rename()

    assert "ClickNick moved nothing" in errors[0]
    assert (plant.old / ".clicknick.toml").is_file()
    assert not target.exists()


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        (lambda s: setattr(s, "simulation", SimpleNamespace(enabled=True)), "Stop it"),
        (lambda s: setattr(s, "simulator", MagicMock()), "Close the Simulator"),
        (lambda s: s.analysis.mark_building(), "building"),
        (lambda s: setattr(s, "_build_running", True), "building"),
        (None, "Review Changes"),
    ],
    ids=["simulation", "simulator-window", "build", "build-worker", "review-changes"],
)
def test_the_move_is_refused_and_says_why(plant, ask, monkeypatch, setup, reason) -> None:
    session = _session(plant.config)
    if setup is not None:
        setup(session)
    _app, workspace = _controller(session, review_open=setup is None)
    ask.answers = [plant.old.parent / "Prewash1"]
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)

    workspace._move_or_rename()

    assert reason in showerror.call_args.args[1]
    assert ask.name is None
    assert session.pairing.config == plant.config
    assert (plant.old / ".clicknick.toml").is_file()


def test_the_list_of_another_workspace_leaves_out_the_one_in_use(plant, tmp_path) -> None:
    second = _workspace(tmp_path / "Backup" / "Prewash1", "Prewash1")
    session = _session(plant.config)
    session.pairing = WorkspacePairing(plant.config, [plant.config, second])
    _app, workspace = _controller(session)

    view = workspace._setup_view_state(session)

    assert view.known == (str(second.workspace_path),)


def test_a_workspace_picked_in_use_another_workspace_asks_before_the_switch(
    plant, tmp_path, monkeypatch
) -> None:
    second = _workspace(tmp_path / "Backup" / "Prewash1", "Prewash1")
    session = _session(plant.config)
    session.pairing = WorkspacePairing(plant.config, [plant.config, second])
    _app, workspace = _controller(session)
    workspace._show_plc_name_in_click = MagicMock()
    asked = MagicMock(return_value=False)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askokcancel", asked)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askyesno", asked)

    workspace._on_config_selected(str(second.workspace_path))

    asked.assert_called_once()
    assert str(second.workspace_path) in asked.call_args.args[1]
    assert session.pairing.config == plant.config


def _snapshot(folder: Path) -> dict[str, bytes]:
    """Return each file in *folder* but its ``.clicknick.toml``, with its bytes."""
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file() and path.name != ".clicknick.toml"
    }


@pytest.fixture
def spare(plant, tmp_path):
    """A second workspace for the same PLC. It and the one in use each hold their own tests."""
    spare = _workspace(tmp_path / "Spare" / "Prewash1")
    (spare.workspace_path / "tests").mkdir()
    (spare.workspace_path / "tests" / "test_spare.py").write_text("# spare\n", encoding="utf-8")
    (plant.old / "tests").mkdir()
    (plant.old / "tests" / "test_current.py").write_text("# current\n", encoding="utf-8")
    return spare


def _switch(plant, spare, monkeypatch, pick):
    """Pick *spare* with *pick* while the project uses *plant*'s workspace, and answer Yes.

    Check that nothing was copied into either workspace and that no workspace was made.
    Return the session, the app and the question.
    """
    session = _session(plant.config)
    session.pairing = WorkspacePairing(plant.config, [plant.config, spare])
    app, workspace = _controller(session)
    workspace._show_plc_name_in_click = MagicMock()
    asked = MagicMock(return_value=True)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askokcancel", asked)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askyesno", MagicMock())
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", MagicMock())
    monkeypatch.setattr(
        "clicknick.workspace_controller.filedialog.askdirectory",
        MagicMock(return_value=str(spare.workspace_path)),
    )
    current_files = _snapshot(plant.old)
    spare_files = _snapshot(spare.workspace_path)
    sidecars = sorted(_locator()["sidecars"])

    pick(workspace)

    assert _snapshot(plant.old) == current_files
    assert _snapshot(spare.workspace_path) == spare_files
    assert sorted(_locator()["sidecars"]) == sidecars
    return session, app, asked


def test_a_known_workspace_picked_in_use_another_workspace_is_used_as_it_is(
    plant, spare, monkeypatch
) -> None:
    session, app, asked = _switch(
        plant,
        spare,
        monkeypatch,
        lambda workspace: workspace._on_config_selected(str(spare.workspace_path)),
    )

    asked.assert_called_once()
    question = asked.call_args.args[1]
    assert f"This project will use the workspace at {spare.workspace_path}." in question
    assert f"The workspace at {plant.old} stays where it is" in question
    assert session.pairing.config.workspace_path == spare.workspace_path
    app._start_analysis_build.assert_called_once_with()


def test_a_workspace_found_in_use_another_workspace_is_used_as_it_is(
    plant, spare, monkeypatch
) -> None:
    session, app, asked = _switch(
        plant, spare, monkeypatch, lambda workspace: workspace._select_existing()
    )

    asked.assert_called_once()
    assert session.pairing.config.workspace_path == spare.workspace_path
    app._start_analysis_build.assert_called_once_with()


def test_choose_folder_refuses_a_folder_inside_another_workspace(plant, monkeypatch) -> None:
    session = _session(plant.config)
    session.pairing = WorkspacePairing()
    _app, workspace = _controller(session)
    workspace._show_plc_name_in_click = MagicMock()
    inside = plant.other.workspace_path / "notes"
    inside.mkdir()
    monkeypatch.setattr(
        "clicknick.workspace_controller.filedialog.askdirectory",
        MagicMock(return_value=str(inside)),
    )
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)

    workspace._select_location()

    assert "is inside the workspace at" in showerror.call_args.args[1]
    assert session.pending_workspace is None
    assert not sidecar_path_for(inside).exists()


# -- The windows ----------------------------------------------------------------------


def _view(workspace: Path | None, known: tuple[str, ...] = ()) -> SetupView:
    return SetupView(
        plc_name="Prewash1",
        workspace=workspace,
        note="",
        add_button=None,
        add_detail="",
        known=known,
        home_choice="each",
        home_folder=Path("C:/Users/Engineer/Documents/ClickNick"),
        home_error=None,
    )


@pytest.fixture
def setup_window(tk_root):
    actions = SetupActions(
        open_folder=MagicMock(),
        move=MagicMock(),
        add=MagicMock(),
        known_selected=MagicMock(),
        find_existing=MagicMock(),
        choose_folder=MagicMock(),
        choose_home=MagicMock(),
        change_home_folder=MagicMock(),
        close=MagicMock(),
    )
    window = WorkspaceSetupWindow(tk_root, actions)
    yield window, actions
    window.window.destroy()


def test_the_this_plc_row_moves_the_workspace(setup_window) -> None:
    window, actions = setup_window
    window.show(_view(Path("D:/Plants/Prewash1 Workspace")))

    window.move_button.invoke()

    actions.move.assert_called_once_with()
    assert window.switch_button.cget("text") == "Use Another Workspace..."


def test_use_another_workspace_offers_only_existing_workspaces(setup_window) -> None:
    window, actions = setup_window
    other = r"E:\Spare\Prewash1"
    window.show(_view(Path("D:/Plants/Prewash1"), known=(other,)))

    menu = window.build_switch_menu()

    labels = [
        menu.entrycget(index, "label")
        for index in range(menu.index("end") + 1)
        if menu.type(index) == "command"
    ]
    assert labels == [other, "Find Existing..."]
    menu.invoke(0)
    actions.known_selected.assert_called_once_with(other)
    menu.invoke(2)
    actions.find_existing.assert_called_once_with()
    actions.choose_folder.assert_not_called()


def test_the_move_window_starts_in_the_same_folder_with_the_plc_folder_name(tk_root) -> None:
    accept = MagicMock(return_value=None)
    workspace = Path("D:/Plants/Prewash1 Workspace")
    dialog = MoveWorkspaceDialog(tk_root, workspace, "Prewash1", accept)

    assert dialog.target() == Path("D:/Plants/Prewash1")
    assert dialog.target_var.get() == f"ClickNick will move the workspace to {dialog.target()}."
    dialog._move()

    accept.assert_called_once_with(Path("D:/Plants/Prewash1"))
    assert dialog.result == Path("D:/Plants/Prewash1")


def test_the_move_window_stays_open_and_says_why_a_move_failed(tk_root) -> None:
    dialog = MoveWorkspaceDialog(
        tk_root, Path("D:/Plants/Prewash1 Workspace"), "Prewash1", MagicMock(return_value="Busy.")
    )

    dialog._move()

    assert dialog.result is None
    assert dialog.error_var.get() == "Busy."
    assert dialog.window.winfo_exists()
    dialog._cancel()
