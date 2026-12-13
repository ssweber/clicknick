"""Durable PLC-owned workspace configuration behavior."""

from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from clicknick.app import ClickNickApp
from clicknick.connection_controller import ConnectionController
from clicknick.connection_session import ClickConnection, ConnectionSession, no_workspace_reason
from clicknick.services.analysis_service import _publish_generated_project
from clicknick.services.project_workspace import (
    backup_plc_source,
    older_plc_backups,
    plc_backup_time,
    plc_source_is_modified,
    record_generated_plc_source,
    workspace_writing,
)
from clicknick.services.settings_file import WorkspaceHome
from clicknick.services.unreadable_file import UnreadableFileError
from clicknick.services.workspace_guide import (
    AGENTS_GUIDE,
    BUILD_FAILED_FILE,
    README_GUIDE,
    agents_guide,
    build_failed_text,
    readme_guide,
    write_guides,
)
from clicknick.services.workspace_mirror import (
    ProjectWorkspaceConfig,
    WorkspacePairing,
    drive_is_connected,
    find_project_configs,
    get_workspace_directory_info,
    load_project_workspace_config,
    make_home_workspace,
    pair_workspace,
    preferred_project_config,
    remember_project_sidecar,
    save_project_workspace_config,
    sidecar_path_for,
    sync_workspace_to_mirror,
    unreachable_message,
    validate_mirror_destination,
    workspace_folder_name,
)
from clicknick.utils.dialog_queue import DialogQueue
from clicknick.workspace_controller import WorkspaceController

_EACH_PLC = WorkspaceHome()


def _app(session, home: WorkspaceHome | None = _EACH_PLC) -> ClickNickApp:
    """Return an app connected through *session* (or to nothing), with Workspace setup mocked.

    *home* is where the user chose to make new workspaces. The default is a folder for each
    PLC, so Workspace setup asks no question about it.
    """
    app = ClickNickApp.__new__(ClickNickApp)
    app.settings = MagicMock(workspace_home=home)
    app._dialogs = DialogQueue()
    app._request_ui_refresh = MagicMock()
    app.root = MagicMock()
    app._session = session
    app._update_status = MagicMock()
    app._start_analysis_build = MagicMock()
    app.plc_name_var = MagicMock()
    app._workspace = WorkspaceController(app)
    return app


def _config(home: Path, plc_name: str = "Line 1") -> ProjectWorkspaceConfig:
    """Return the config of *plc_name*'s workspace in *home*, a folder for all PLCs."""
    workspace = sidecar_path_for(home / workspace_folder_name(plc_name)).parent
    return ProjectWorkspaceConfig(
        plc_name=plc_name,
        workspace_path=workspace,
    )


def _write_workspace(root: Path, main: str = "generated\n") -> Path:
    (root / "src" / "plc").mkdir(parents=True)
    (root / "src" / "plc" / "main.py").write_text(main, encoding="utf-8")
    (root / "csv").mkdir()
    (root / "csv" / "main.csv").write_text("rung\n", encoding="utf-8")
    (root / "nicknames.csv").write_text("nickname\n", encoding="utf-8")
    (root / "project_to_csv.py").write_text("# exporter\n", encoding="utf-8")
    (root / "run.py").write_text("# runner\n", encoding="utf-8")
    return root


def test_workspace_contains_its_own_plc_identity_file(tmp_path: Path) -> None:
    config = _config(tmp_path, "Line 1")

    sidecar = save_project_workspace_config(config)
    loaded = load_project_workspace_config(sidecar)

    assert sidecar == tmp_path / "Line-1" / ".clicknick.toml"
    text = sidecar.read_text(encoding="utf-8")
    assert 'name = "Line 1"' in text
    assert "[workspace]" not in text
    assert "project_files" not in text
    assert loaded == config


def test_the_sidecar_records_the_project_files_and_stays_version_1(tmp_path: Path) -> None:
    config = _config(tmp_path, "Line 1").with_project_file("Line1-A.ckp")
    config = config.with_project_file("Line1-B.ckp").with_project_file("line1-a.CKP")

    sidecar = save_project_workspace_config(config)

    text = sidecar.read_text(encoding="utf-8")
    assert "version = 1" in text
    assert 'project_files = ["Line1-A.ckp", "Line1-B.ckp"]' in text
    loaded = load_project_workspace_config(sidecar)
    assert loaded.project_files == ("Line1-A.ckp", "Line1-B.ckp")
    assert loaded.serves("LINE1-b.ckp")
    assert not loaded.serves("Other.ckp")


def test_a_sidecar_with_no_project_files_serves_every_project(tmp_path: Path) -> None:
    sidecar = save_project_workspace_config(_config(tmp_path, "Line 1"))

    loaded = load_project_workspace_config(sidecar)

    assert loaded.project_files == ()
    assert loaded.serves("Anything.ckp")


def test_a_sidecar_whose_project_files_are_not_names_is_refused(tmp_path: Path) -> None:
    sidecar = tmp_path / ".clicknick.toml"
    sidecar.write_text('version = 1\n[plc]\nname = "Line 1"\nproject_files = [1]\n', "utf-8")

    with pytest.raises(ValueError, match="project_files"):
        load_project_workspace_config(sidecar)


def test_sidecar_filename_must_match_stored_plc_name(tmp_path: Path) -> None:
    sidecar = tmp_path / "Wrong.clicknick.toml"
    sidecar.write_text(
        'version = 1\n[plc]\nname = "Right"\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="not a ClickNick project sidecar"):
        load_project_workspace_config(sidecar)


# Project.ini as CLICK writes it. CLICK 3 stores the PLC name in [PLCName]. CLICK 4 stores it in
# [Sec20] Key1. Both write the line, and leave it empty when the PLC has no name.
_PROJECT_INI_NAMES = [
    pytest.param(b"[PLCName]\r\nPLCName=Line 1\r\n[Next]\r\nValue=1\r\n", "Line 1", id="click3"),
    pytest.param(
        b"[Sec21]\r\nKey1=1\r\n[Sec20]\r\nKey1=AutoDayTankFill\r\n[Sec22]\r\n",
        "AutoDayTankFill",
        id="click4",
    ),
    pytest.param(b"[Sec21]\r\nKey1=1\r\n[Sec20]\r\nKey1=\r\n", None, id="click4-unnamed"),
    # CLICK 4 shows the [Sec20] name, not a [PLCName] that another tool added.
    pytest.param(
        b"[PLCName]\r\nPLCName=Old\r\n[Sec21]\r\nKey1=1\r\n[Sec20]\r\nKey1=New\r\n",
        "New",
        id="click4-stray-plcname",
    ),
    pytest.param(b"PLCName=Line 1\r\n", None, id="no-section-header"),
    pytest.param(b"[PLCName]\r\nPLCName=\xff\xfe\r\n", None, id="not-utf8"),
    pytest.param(None, None, id="missing"),
]


def _click_temp(monkeypatch, tmp_path: Path, project_ini: bytes | None) -> None:
    if project_ini is not None:
        (tmp_path / "Project.ini").write_bytes(project_ini)
    monkeypatch.setattr(
        "clicknick.utils.click_temp.click_temp_dir", MagicMock(return_value=tmp_path)
    )


@pytest.mark.parametrize(("project_ini", "expected"), _PROJECT_INI_NAMES)
def test_current_plc_name_reads_click_3_and_4_project_ini(
    monkeypatch, tmp_path: Path, project_ini: bytes | None, expected: str | None
) -> None:
    _click_temp(monkeypatch, tmp_path, project_ini)
    app = _app(ConnectionSession(ClickConnection("1", 123, "Example.ckp")))

    assert app._workspace.plc_name() == expected


@pytest.mark.parametrize(("project_ini", "expected"), _PROJECT_INI_NAMES)
def test_simulation_key_is_the_plc_name_else_the_project_name(
    monkeypatch, tmp_path: Path, project_ini: bytes | None, expected: str | None
) -> None:
    _click_temp(monkeypatch, tmp_path, project_ini)
    session = ConnectionSession(ClickConnection("1", 123, "Example.ckp"))

    assert session._simulation_key() == (expected or "Example")


def test_workspace_setup_writes_the_plc_name_where_click_4_reads_it(
    monkeypatch, tmp_path: Path
) -> None:
    project_ini = b"[Sec21]\r\nKey1=1\r\n[Sec20]\r\nKey1=\r\n[Sec22]\r\n"
    _click_temp(monkeypatch, tmp_path, project_ini)
    monkeypatch.setattr(
        "clicknick.workspace_controller.simpledialog.askstring", MagicMock(return_value="Line 1")
    )
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showinfo", MagicMock())
    app = _app(ConnectionSession(ClickConnection("1", 123, "Example.ckp"), has_database=True))

    assert app._workspace._ensure_plc_name() == "Line 1"
    assert (tmp_path / "Project.ini").read_bytes() == (
        b"[Sec21]\r\nKey1=1\r\n[Sec20]\r\nKey1=Line 1\r\n[Sec22]\r\n"
    )
    assert app._workspace.plc_name() == "Line 1"


# The Project.ini that CLICK 4.00 wrote for a new project, before anyone saved its hardware
# configuration. It has no [Sec20], [Sec21] or [PLCName] section.
_NEW_CLICK_4_PROJECT_INI = (
    Path(__file__).parent / "fixtures" / "Project_click4_new.ini"
).read_bytes()


def test_name_plc_writes_the_name_where_a_new_click_4_project_shows_it(
    monkeypatch, tmp_path: Path
) -> None:
    from pyclickplc.project import read_plc_name

    _click_temp(monkeypatch, tmp_path, _NEW_CLICK_4_PROJECT_INI)
    monkeypatch.setattr(
        "clicknick.workspace_controller.simpledialog.askstring", MagicMock(return_value="Line 1")
    )
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showinfo", MagicMock())
    app = _app(ConnectionSession(ClickConnection("1", 123, "Example.ckp"), has_database=True))

    assert app._workspace._ensure_plc_name() == "Line 1"
    project_ini = tmp_path / "Project.ini"
    assert project_ini.read_bytes() == _NEW_CLICK_4_PROJECT_INI + b"[Sec20]\r\nKey1=Line 1\r\n"
    assert read_plc_name(project_ini) == "Line 1"


def test_workspace_setup_moves_an_old_plc_name_to_where_click_4_shows_it(
    monkeypatch, tmp_path: Path
) -> None:
    # ClickNick 0.24.1 named a new CLICK 4 project in [PLCName], and CLICK 4 showed no name.
    old = _NEW_CLICK_4_PROJECT_INI + b"[PLCName]\r\nPLCName=Legacy\r\n"
    _click_temp(monkeypatch, tmp_path, old)
    ask_name = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.simpledialog.askstring", ask_name)
    app = _app(ConnectionSession(ClickConnection("1", 123, "Example.ckp"), has_database=True))
    project_ini = tmp_path / "Project.ini"

    assert app._workspace._ensure_plc_name() == "Legacy"
    healed = project_ini.read_bytes()
    assert healed == old + b"[Sec20]\r\nKey1=Legacy\r\n"
    written = project_ini.stat().st_mtime_ns

    assert app._workspace._ensure_plc_name() == "Legacy"
    assert project_ini.read_bytes() == healed
    assert project_ini.stat().st_mtime_ns == written
    ask_name.assert_not_called()
    app._update_status.assert_not_called()


def test_workspace_setup_leaves_project_ini_alone_until_the_database_is_read(
    monkeypatch, tmp_path: Path
) -> None:
    old = _NEW_CLICK_4_PROJECT_INI + b"[PLCName]\r\nPLCName=Legacy\r\n"
    _click_temp(monkeypatch, tmp_path, old)
    app = _app(ConnectionSession(ClickConnection("1", 123, "Example.ckp")))

    assert app._workspace._ensure_plc_name() == "Legacy"
    assert (tmp_path / "Project.ini").read_bytes() == old


@pytest.mark.parametrize("error", [OSError("Access is denied"), ValueError("bad line")])
def test_a_failed_move_of_an_old_plc_name_does_not_stop_workspace_setup(
    monkeypatch, tmp_path: Path, error: Exception
) -> None:
    _click_temp(
        monkeypatch, tmp_path, _NEW_CLICK_4_PROJECT_INI + b"[PLCName]\r\nPLCName=Legacy\r\n"
    )
    monkeypatch.setattr("pyclickplc.project.write_plc_name", MagicMock(side_effect=error))
    ask_name = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.simpledialog.askstring", ask_name)
    app = _app(ConnectionSession(ClickConnection("1", 123, "Example.ckp"), has_database=True))

    assert app._workspace._ensure_plc_name() == "Legacy"
    ask_name.assert_not_called()
    app._update_status.assert_called_once()
    message, style = app._update_status.call_args.args
    assert str(error) in message
    assert style == "error"


@pytest.mark.parametrize(
    ("project_ini", "expected"),
    [
        pytest.param(
            b"[PLCName]\r\nPLCName=Line 1\r\n[Next]\r\nValue=1\r\n", "Line 1", id="click3"
        ),
        # validate_click_name rejects the dot. ClickNick never wrote such a name.
        pytest.param(b"[PLCName]\r\nPLCName=Line.1\r\n", "Line.1", id="click3-dot"),
        pytest.param(
            b"[Sec21]\r\nKey1=1\r\n[Sec20]\r\nKey1=Line.1\r\n[Sec22]\r\n",
            "Line.1",
            id="click4-dot",
        ),
    ],
)
def test_workspace_setup_leaves_a_plc_name_that_click_shows_alone(
    monkeypatch, tmp_path: Path, project_ini: bytes, expected: str
) -> None:
    _click_temp(monkeypatch, tmp_path, project_ini)
    path = tmp_path / "Project.ini"
    written = path.stat().st_mtime_ns
    app = _app(ConnectionSession(ClickConnection("1", 123, "Example.ckp"), has_database=True))

    assert app._workspace._ensure_plc_name() == expected
    assert path.read_bytes() == project_ini
    assert path.stat().st_mtime_ns == written
    app._update_status.assert_not_called()


@pytest.mark.parametrize(
    ("plc_name", "folder"),
    [("Laser Ball", "Laser-Ball"), (" Case Packer 2 ", "Case-Packer-2"), ("Line_1", "Line_1")],
)
def test_a_plc_folder_has_no_suffix_and_a_dash_for_each_space(plc_name, folder) -> None:
    assert workspace_folder_name(plc_name) == folder


@pytest.mark.parametrize("plc_name", ["CON", "nul", "Aux", "prn", "COM1", "lpt9"])
def test_a_plc_name_that_windows_keeps_for_a_device_gets_no_folder(plc_name) -> None:
    with pytest.raises(ValueError, match="for a device"):
        workspace_folder_name(plc_name)


@pytest.mark.parametrize("plc_name", ["COM10", "CON1", "Console", "NUL-1"])
def test_a_name_near_a_device_name_gets_a_folder(plc_name) -> None:
    assert workspace_folder_name(plc_name) == plc_name


def test_the_sidecar_path_is_in_the_workspace_folder(tmp_path: Path) -> None:
    assert (
        sidecar_path_for(tmp_path / "Laser-Ball")
        == (tmp_path / "Laser-Ball" / ".clicknick.toml").resolve()
    )


def test_locator_matches_plc_name_regardless_of_project_filename(tmp_path: Path) -> None:
    locator = tmp_path / "local" / "project-sidecars.json"
    config = _config(tmp_path / "home", "Machine")
    sidecar = save_project_workspace_config(config)
    remember_project_sidecar(sidecar, locator)
    remember_project_sidecar(sidecar, locator)

    assert find_project_configs("machine", locator) == [config]
    assert find_project_configs("Other", locator) == []


def test_locator_remembers_explicit_preference_among_matching_workspaces(
    tmp_path: Path,
) -> None:
    locator = tmp_path / "project-sidecars.json"
    first = _config(tmp_path / "one", "Mixer")
    second = _config(tmp_path / "two", "Mixer")
    for config in (first, second):
        remember_project_sidecar(save_project_workspace_config(config), locator)

    matches = find_project_configs("MIXER", locator)
    assert set(matches) == {first, second}
    assert preferred_project_config("Mixer", matches, locator) is None

    remember_project_sidecar(second.sidecar_path, locator, preferred_for="Mixer")

    assert preferred_project_config("mixer", matches, locator) == second
    payload = json.loads(locator.read_text(encoding="utf-8"))
    assert payload["preferred"]["mixer"] == str(second.sidecar_path)


def test_sync_overwrites_only_owned_paths_and_never_deletes(tmp_path: Path) -> None:
    source = _write_workspace(tmp_path / "active", main="proposal\n")
    (source / ".clicknick.toml").write_text("source identity\n", encoding="utf-8")
    (source / "tests").mkdir()
    (source / "tests" / "test_smoke.py").write_text("source test\n", encoding="utf-8")
    (source / "docs").mkdir()
    (source / "docs" / "new.md").write_text("new doc\n", encoding="utf-8")
    (source / "backup").mkdir()
    (source / "backup" / "secret.py").write_text("backup\n", encoding="utf-8")
    (source / ".venv").mkdir()
    (source / ".venv" / "marker").write_text("large\n", encoding="utf-8")

    mirror = tmp_path / "Example Workspace"
    (mirror / "src" / "plc").mkdir(parents=True)
    (mirror / "src" / "plc" / "main.py").write_text("old\n", encoding="utf-8")
    (mirror / "src" / "plc" / "user_module.py").write_text("keep\n", encoding="utf-8")
    record_generated_plc_source(mirror)
    (mirror / "tests").mkdir()
    (mirror / "tests" / "test_smoke.py").write_text("user test\n", encoding="utf-8")
    (mirror / "notes.md").write_text("keep notes\n", encoding="utf-8")

    result = sync_workspace_to_mirror(source, mirror)

    assert result.mirror_path == mirror.resolve()
    assert result.copied_files >= 6
    assert (mirror / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "proposal\n"
    assert (mirror / "src" / "plc" / "user_module.py").read_text(encoding="utf-8") == "keep\n"
    assert (mirror / "tests" / "test_smoke.py").read_text(encoding="utf-8") == "user test\n"
    assert (mirror / "docs" / "new.md").is_file()
    assert (mirror / "notes.md").is_file()
    assert not (mirror / "backup" / "secret.py").exists()
    assert not (mirror / "backup" / "src").exists()
    assert not (mirror / ".venv").exists()
    assert not (mirror / ".clicknick.toml").exists()


def test_sync_replaces_pyrungs_guidance_and_keeps_the_users(tmp_path: Path) -> None:
    """A mirror made before ClickNick added its guide used to keep pyrung's old files."""
    source = _write_workspace(tmp_path / "active", main="proposal\n")
    (source / "AGENTS.pyrung.md").write_text("guidance\n\n## ClickNick\n", encoding="utf-8")
    (source / "README.pyrung.md").write_text("readme with the guide line\n", encoding="utf-8")
    (source / "AGENTS.md").write_text("generated seed\n", encoding="utf-8")
    mirror = tmp_path / "Example Workspace"
    mirror.mkdir()
    (mirror / "AGENTS.pyrung.md").write_text("old guidance\n", encoding="utf-8")
    (mirror / "README.pyrung.md").write_text("old readme\n", encoding="utf-8")
    (mirror / "AGENTS.md").write_text("user notes\n", encoding="utf-8")

    sync_workspace_to_mirror(source, mirror)

    assert (mirror / "AGENTS.pyrung.md").read_text(encoding="utf-8") == (
        "guidance\n\n## ClickNick\n"
    )
    assert (mirror / "README.pyrung.md").read_text(encoding="utf-8") == (
        "readme with the guide line\n"
    )
    assert (mirror / "AGENTS.md").read_text(encoding="utf-8") == "user notes\n"


def test_sync_replaces_the_first_export_beside_the_code(tmp_path: Path) -> None:
    """project_to_csv.py compares the code with nicknames.pyrung.csv from the same build."""
    source = _write_workspace(tmp_path / "active", main="proposal\n")
    (source / "nicknames.pyrung.csv").write_text("this build\n", encoding="utf-8")
    record_generated_plc_source(source)
    mirror = tmp_path / "Example Workspace"
    mirror.mkdir()
    (mirror / "nicknames.pyrung.csv").write_text("an earlier build\n", encoding="utf-8")

    sync_workspace_to_mirror(source, mirror)

    assert (mirror / "nicknames.pyrung.csv").read_text(encoding="utf-8") == "this build\n"

    # A workspace that an older pyrung built has none, so the mirror keeps none either.
    (source / "nicknames.pyrung.csv").unlink()
    sync_workspace_to_mirror(source, mirror)

    assert not (mirror / "nicknames.pyrung.csv").exists()
    assert (mirror / "nicknames.csv").read_text(encoding="utf-8") == "nickname\n"


def test_sync_removes_the_mirrors_nicknames_when_the_workspace_has_none(tmp_path: Path) -> None:
    """A stale nicknames.csv without its export would stop project_to_csv.py."""
    source = _write_workspace(tmp_path / "active", main="proposal\n")
    (source / "nicknames.csv").unlink()
    record_generated_plc_source(source)
    mirror = tmp_path / "Example Workspace"
    mirror.mkdir()
    (mirror / "nicknames.csv").write_text("an earlier build\n", encoding="utf-8")
    (mirror / "nicknames.pyrung.csv").write_text("an earlier build\n", encoding="utf-8")

    sync_workspace_to_mirror(source, mirror)

    assert not (mirror / "nicknames.csv").exists()
    assert not (mirror / "nicknames.pyrung.csv").exists()


def test_a_kept_mirror_source_keeps_its_own_export(tmp_path: Path) -> None:
    """tag apply diffs the mirror's src/plc with the export of the build that wrote it."""
    source = _write_workspace(tmp_path / "active", main="generated\n")
    (source / "nicknames.pyrung.csv").write_text("the workspace's build\n", encoding="utf-8")
    record_generated_plc_source(source)
    mirror = _write_workspace(tmp_path / "Example Workspace", main="generated\n")
    (mirror / "nicknames.pyrung.csv").write_text("the mirror's build\n", encoding="utf-8")
    record_generated_plc_source(mirror)
    (mirror / "src" / "plc" / "main.py").write_text("unpasted edits\n", encoding="utf-8")

    assert sync_workspace_to_mirror(source, mirror).kept_source

    for root in (mirror, mirror / "backup"):
        assert (root / "nicknames.pyrung.csv").read_text(encoding="utf-8") == "the mirror's build\n"


def _built_workspace(root: Path, build: str) -> Path:
    """Write a workspace that *build* generated, with its export and the stamp that names it."""
    from clicknick.services.project_workspace import write_export_stamp

    _write_workspace(root, main=f"generated by {build}\n")
    (root / "nicknames.csv").write_text(f"nicknames of {build}\n", encoding="utf-8")
    (root / "nicknames.pyrung.csv").write_text(f"export of {build}\n", encoding="utf-8")
    write_export_stamp(root)
    record_generated_plc_source(root)
    return root


def test_a_sync_that_stops_part_way_leaves_a_pair_that_tag_apply_refuses(
    tmp_path: Path, monkeypatch
) -> None:
    """The sync copies src/plc first. A failed copy of nicknames.csv leaves it beside A's export."""
    from clicknick.live.tag_commands import NoTagBaselineError, _load_export_rows
    from clicknick.services import workspace_mirror
    from clicknick.services.project_workspace import export_matches_stamp

    source = _built_workspace(tmp_path / "active", "build B")
    mirror = _built_workspace(tmp_path / "Example Workspace", "build A")
    copy = workspace_mirror._copy_file

    def failing_copy(source_file: Path, destination: Path, *, overwrite: bool) -> bool:
        if destination == mirror / "nicknames.csv":
            raise PermissionError("nicknames.csv is open in Excel")
        return copy(source_file, destination, overwrite=overwrite)

    monkeypatch.setattr(workspace_mirror, "_copy_file", failing_copy)
    with pytest.raises(PermissionError):
        sync_workspace_to_mirror(source, mirror)
    monkeypatch.undo()

    main = mirror / "src" / "plc" / "main.py"
    assert main.read_text(encoding="utf-8") == "generated by build B\n"
    assert not export_matches_stamp(mirror)
    with pytest.raises(NoTagBaselineError):
        _load_export_rows(mirror)

    # The retry keeps the mirror's src/plc as an edit and backs it up with the export beside it
    assert sync_workspace_to_mirror(source, mirror).kept_source
    for root in (mirror, mirror / "backup"):
        assert not export_matches_stamp(root)


def test_a_sync_that_stops_before_the_new_stamp_leaves_no_stamp(
    tmp_path: Path, monkeypatch
) -> None:
    """A drive may list the stamp after tags.py. A copy that stops there must not keep A's stamp."""
    from clicknick.live.tag_commands import NoTagBaselineError, _load_export_rows
    from clicknick.services import workspace_mirror
    from clicknick.services.project_workspace import EXPORT_STAMP_NAME, export_matches_stamp

    source = _built_workspace(tmp_path / "active", "build B")
    mirror = _built_workspace(tmp_path / "Example Workspace", "build A")
    stamp = mirror / "src" / "plc" / EXPORT_STAMP_NAME
    copy = workspace_mirror._copy_file

    def failing_copy(source_file: Path, destination: Path, *, overwrite: bool) -> bool:
        if destination == stamp:
            raise PermissionError("the stamp is open in another program")
        return copy(source_file, destination, overwrite=overwrite)

    monkeypatch.setattr(workspace_mirror, "_copy_file", failing_copy)
    with pytest.raises(PermissionError):
        sync_workspace_to_mirror(source, mirror)
    monkeypatch.undo()

    main = mirror / "src" / "plc" / "main.py"
    assert main.read_text(encoding="utf-8") == "generated by build B\n"
    assert not stamp.exists()
    assert not export_matches_stamp(mirror)
    with pytest.raises(NoTagBaselineError):
        _load_export_rows(mirror)


@pytest.mark.parametrize("old_mirror_guides", [False, True])
def test_sync_writes_the_persistent_guides_into_the_mirror(
    tmp_path: Path, old_mirror_guides: bool
) -> None:
    """The active workspace is temporary, so its guides say that CLICK deletes the folder."""
    source = _write_workspace(tmp_path / "active", main="proposal\n")
    write_guides(source, "temporary")
    mirror = tmp_path / "Example Workspace"
    mirror.mkdir()
    if old_mirror_guides:
        (mirror / AGENTS_GUIDE).write_text("old agent guide\n", encoding="utf-8")
        (mirror / README_GUIDE).write_text("old engineer note\n", encoding="utf-8")

    sync_workspace_to_mirror(source, mirror)

    assert (mirror / AGENTS_GUIDE).read_text(encoding="utf-8") == agents_guide("persistent")
    assert (mirror / README_GUIDE).read_text(encoding="utf-8") == readme_guide("persistent")
    assert "deletes this folder" in readme_guide("temporary")
    assert "deletes this folder" not in (mirror / README_GUIDE).read_text(encoding="utf-8")


def test_keeping_a_mirrors_edited_source_keeps_its_earlier_backup(tmp_path: Path) -> None:
    source = _write_workspace(tmp_path / "active", main="generated\n")
    record_generated_plc_source(source)
    mirror = _write_workspace(tmp_path / "Example Workspace", main="generated\n")
    record_generated_plc_source(mirror)
    earlier = mirror / "backup" / "src" / "plc"
    earlier.mkdir(parents=True)
    (earlier / "main.py").write_text("earlier edits\n", encoding="utf-8")
    (mirror / "src" / "plc" / "main.py").write_text("unpasted edits\n", encoding="utf-8")

    result = sync_workspace_to_mirror(source, mirror)

    assert result.kept_source
    assert (earlier / "main.py").read_text(encoding="utf-8") == "unpasted edits\n"
    (older,) = older_plc_backups(mirror)
    older_main = mirror / "backup" / "older" / older / "src" / "plc" / "main.py"
    assert older_main.read_text(encoding="utf-8") == "earlier edits\n"

    sync_workspace_to_mirror(source, mirror)

    assert older_plc_backups(mirror) == [older]


def _generated(root: Path, main: str) -> Path:
    (root / "src" / "plc").mkdir(parents=True)
    (root / "src" / "plc" / "main.py").write_text(main, encoding="utf-8")
    (root / "project_to_csv.py").write_text("# exporter\n", encoding="utf-8")
    return root


def _choose_existing_workspace(
    monkeypatch,
    source: Path,
    mirror: Path,
    analysis: object | None = None,
    ensure_plc_name: MagicMock | None = None,
) -> MagicMock:
    """Pick *mirror* in Workspace setup while *source* is the active workspace.

    If *mirror* exists, it is a workspace, so it gets a sidecar first. *analysis* is the
    connection's analysis, if the test needs it. *ensure_plc_name* stands in for asking the
    PLC name. Return the mocked messagebox.showerror.
    """
    if mirror.is_dir():
        save_project_workspace_config(ProjectWorkspaceConfig("Line1", mirror))
    monkeypatch.setattr("clicknick.services.workspace_mirror.remember_project_sidecar", MagicMock())
    monkeypatch.setattr(
        "clicknick.workspace_controller.messagebox.askokcancel", MagicMock(return_value=True)
    )
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)

    app = _app(
        MagicMock(
            click=ClickConnection("1", 2, "Line1.ckp"),
            pairing=WorkspacePairing(),
            setup_window=None,
            pending_workspace=ProjectWorkspaceConfig("Line1", mirror),
        )
    )
    if analysis is not None:
        app._session.analysis = analysis
    workspace = app._workspace
    workspace._ensure_plc_name = ensure_plc_name or MagicMock(return_value="Line1")
    workspace.source_dir = MagicMock(return_value=source)

    workspace._apply_setup()
    return showerror


def test_choosing_an_existing_workspace_keeps_its_edited_source(
    monkeypatch, tmp_path: Path
) -> None:
    durable = tmp_path / "Line1 Workspace"
    _publish_generated_project(_generated(tmp_path / "g0", "generated A\n"), durable)
    (durable / "src" / "plc" / "main.py").write_text("unpasted edits\n", encoding="utf-8")
    (durable / "src" / "plc" / "user_module.py").write_text("helper\n", encoding="utf-8")
    temporary = tmp_path / "pyrung_project"
    _publish_generated_project(_generated(tmp_path / "g1", "generated B\n"), temporary)

    showerror = _choose_existing_workspace(monkeypatch, temporary, durable)

    showerror.assert_not_called()
    assert (durable / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "unpasted edits\n"
    # The build that follows regenerates src/plc. The edits stay in the backup.
    _publish_generated_project(_generated(tmp_path / "g2", "generated B\n"), durable)
    backup = durable / "backup" / "src" / "plc"
    assert (backup / "main.py").read_text(encoding="utf-8") == "unpasted edits\n"
    assert (backup / "user_module.py").read_text(encoding="utf-8") == "helper\n"


def test_a_chosen_workspace_whose_edited_source_was_kept_shows_as_edited(
    monkeypatch, tmp_path: Path
) -> None:
    durable = tmp_path / "Line1 Workspace"
    _publish_generated_project(_generated(tmp_path / "g0", "generated A\n"), durable)
    (durable / "src" / "plc" / "main.py").write_text("unpasted edits\n", encoding="utf-8")
    temporary = tmp_path / "pyrung_project"
    _publish_generated_project(_generated(tmp_path / "g1", "generated B\n"), temporary)
    assert not plc_source_is_modified(temporary)

    _choose_existing_workspace(monkeypatch, temporary, durable)

    assert (durable / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "unpasted edits\n"
    assert plc_source_is_modified(durable)


def _failed_build() -> object:
    from types import SimpleNamespace

    from clicknick.services.analysis_service import AnalysisStatus

    return SimpleNamespace(
        status=AnalysisStatus.FAILED, project_is_current=False, error="ValueError: bad rung"
    )


def test_setup_refuses_an_earlier_saves_workspace_after_a_failed_build(
    monkeypatch, tmp_path: Path
) -> None:
    temporary = tmp_path / "pyrung_project"
    _publish_generated_project(_generated(tmp_path / "g1", "earlier save\n"), temporary)
    durable = tmp_path / "Line1 Workspace"

    showerror = _choose_existing_workspace(monkeypatch, temporary, durable, _failed_build())

    message = showerror.call_args.args[1]
    assert message.startswith(
        "Could not build the workspace from CLICK's last save. ClickNick will not copy "
        "the workspace of an earlier save into the new folder."
    )
    assert "ValueError: bad rung" in message
    assert not durable.exists()


def test_setup_refused_after_a_failed_build_asks_no_plc_name(monkeypatch, tmp_path: Path) -> None:
    """Setup that is refused does not ask for the PLC name, which is written into CLICK's folder."""
    temporary = tmp_path / "pyrung_project"
    _publish_generated_project(_generated(tmp_path / "g1", "earlier save\n"), temporary)
    ensure_plc_name = MagicMock(return_value="Line1")

    showerror = _choose_existing_workspace(
        monkeypatch, temporary, tmp_path / "Line1 Workspace", _failed_build(), ensure_plc_name
    )

    showerror.assert_called_once()
    ensure_plc_name.assert_not_called()


def test_setup_of_the_active_workspace_after_a_failed_build_copies_nothing_and_is_not_refused(
    monkeypatch, tmp_path: Path
) -> None:
    workspace = tmp_path / "Line1 Workspace"
    _publish_generated_project(_generated(tmp_path / "g1", "earlier save\n"), workspace)

    showerror = _choose_existing_workspace(monkeypatch, workspace, workspace, _failed_build())

    showerror.assert_not_called()
    assert sidecar_path_for(workspace).is_file()


def test_choosing_an_unedited_workspace_takes_the_active_source(
    monkeypatch, tmp_path: Path
) -> None:
    durable = tmp_path / "Line1 Workspace"
    _publish_generated_project(_generated(tmp_path / "g0", "generated A\n"), durable)
    temporary = tmp_path / "pyrung_project"
    _publish_generated_project(_generated(tmp_path / "g1", "generated B\n"), temporary)
    (temporary / "src" / "plc" / "main.py").write_text("agent edits\n", encoding="utf-8")

    showerror = _choose_existing_workspace(monkeypatch, temporary, durable)

    showerror.assert_not_called()
    assert (durable / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "agent edits\n"
    assert not (durable / "backup" / "src" / "plc").exists()
    assert plc_source_is_modified(durable)


def test_choosing_an_edited_workspace_while_the_active_one_is_edited_changes_nothing(
    monkeypatch, tmp_path: Path
) -> None:
    durable = tmp_path / "Line1 Workspace"
    _publish_generated_project(_generated(tmp_path / "g0", "generated A\n"), durable)
    (durable / "src" / "plc" / "main.py").write_text("durable edits\n", encoding="utf-8")
    temporary = tmp_path / "pyrung_project"
    _publish_generated_project(_generated(tmp_path / "g1", "generated B\n"), temporary)
    (temporary / "src" / "plc" / "main.py").write_text("temporary edits\n", encoding="utf-8")
    save_project_workspace_config(ProjectWorkspaceConfig("Line1", durable))
    before = sorted(path.relative_to(durable) for path in durable.rglob("*"))

    showerror = _choose_existing_workspace(monkeypatch, temporary, durable)

    message = showerror.call_args.args[1]
    assert str(durable.resolve() / "src" / "plc") in message
    assert str(temporary.resolve() / "src" / "plc") in message
    assert "Paste or discard" in message
    assert sorted(path.relative_to(durable) for path in durable.rglob("*")) == before
    assert (durable / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "durable edits\n"
    assert plc_source_is_modified(durable)


def test_sync_records_a_mirror_that_took_an_unedited_source_as_that_generation(
    tmp_path: Path,
) -> None:
    """Read and record the generation while the sync holds the workspaces, not around it."""
    source = _write_workspace(tmp_path / "active", main="generated\n")
    record_generated_plc_source(source)
    sync_workspace_to_mirror(source, tmp_path / "Clean Workspace")
    assert not plc_source_is_modified(tmp_path / "Clean Workspace")

    (source / "src" / "plc" / "main.py").write_text("agent edits\n", encoding="utf-8")
    sync_workspace_to_mirror(source, tmp_path / "Edited Workspace")
    assert plc_source_is_modified(tmp_path / "Edited Workspace")


def test_sync_says_when_it_kept_the_mirrors_edited_source(tmp_path: Path) -> None:
    source = _write_workspace(tmp_path / "active", main="proposal\n")
    record_generated_plc_source(source)
    clean = _write_workspace(tmp_path / "Clean Workspace")
    record_generated_plc_source(clean)
    edited = _write_workspace(tmp_path / "Edited Workspace", main="edits\n")

    assert not sync_workspace_to_mirror(source, clean).kept_source
    assert sync_workspace_to_mirror(source, edited).kept_source
    assert sync_workspace_to_mirror(source, tmp_path / "New Workspace").kept_source is False


@pytest.mark.parametrize(
    "content",
    ["[]", "null", '"sidecars"', "[1, 2]", '{"sidecars": "a"}', '{"sidecars": [1]}'],
)
def test_a_locator_that_holds_no_list_of_workspaces_is_never_written_over(
    tmp_path: Path, content: str
) -> None:
    """The file may be a damaged locator that records workspaces, so it is not read as empty."""
    locator = tmp_path / "project-sidecars.json"
    locator.write_text(content, encoding="utf-8")
    config = _config(tmp_path / "home", "Machine")
    sidecar = save_project_workspace_config(config)

    with pytest.raises(UnreadableFileError, match="list of workspaces"):
        find_project_configs("Machine", locator)
    with pytest.raises(UnreadableFileError):
        preferred_project_config("Machine", [config], locator)
    with pytest.raises(UnreadableFileError):
        remember_project_sidecar(sidecar, locator, preferred_for="Machine")
    assert locator.read_text(encoding="utf-8") == content


@pytest.mark.parametrize("name", ["legacy_encodings.json", "unread_comments.json"])
def test_sync_removes_the_mirrors_record_once_the_workspace_has_none(
    tmp_path: Path, name: str
) -> None:
    source = _write_workspace(tmp_path / "active")
    record_generated_plc_source(source)
    record = Path("csv") / name
    (source / record).write_text("[]", encoding="utf-8")
    mirror = tmp_path / "Example Workspace"
    sync_workspace_to_mirror(source, mirror)
    assert (mirror / record).is_file()
    (mirror / "csv" / "user.txt").write_text("keep\n", encoding="utf-8")

    # CLICK saved a clean copy.
    (source / record).unlink()
    sync_workspace_to_mirror(source, mirror)

    assert not (mirror / record).exists()
    assert (mirror / "csv" / "main.csv").is_file()
    assert (mirror / "csv" / "user.txt").is_file()  # Nothing else is removed.


def test_sync_carries_the_failed_build_note_with_csv_and_src_plc(tmp_path: Path) -> None:
    """The mirror says that its code is old exactly when the code that it took is old."""
    source = _write_workspace(tmp_path / "active")
    record_generated_plc_source(source)
    (source / BUILD_FAILED_FILE).write_text(build_failed_text("ValueError: bridge"), "utf-8")
    mirror = tmp_path / "Conveyor"

    sync_workspace_to_mirror(source, mirror)

    assert (mirror / BUILD_FAILED_FILE).read_text("utf-8") == build_failed_text(
        "ValueError: bridge"
    )

    # The next build of the active workspace succeeded.
    (source / BUILD_FAILED_FILE).unlink()
    sync_workspace_to_mirror(source, mirror)

    assert not (mirror / BUILD_FAILED_FILE).exists()


def _stop_at_nicknames(monkeypatch) -> None:
    """Make a sync stop after it copied src/plc and csv/, at the first file of the rest."""
    from clicknick.services import workspace_mirror

    copy = workspace_mirror._copy_file

    def copy_until_nicknames(source: Path, destination: Path, *, overwrite: bool) -> bool:
        if source.name == "nicknames.csv":
            raise PermissionError("nicknames.csv is open in Excel")
        return copy(source, destination, overwrite=overwrite)

    monkeypatch.setattr(workspace_mirror, "_copy_file", copy_until_nicknames)


def test_a_sync_that_stops_early_already_carries_the_failed_build_note(
    tmp_path: Path, monkeypatch
) -> None:
    source = _write_workspace(tmp_path / "active", main="older\n")
    record_generated_plc_source(source)
    (source / BUILD_FAILED_FILE).write_text(build_failed_text("ValueError: bridge"), "utf-8")
    mirror = tmp_path / "Conveyor"
    _stop_at_nicknames(monkeypatch)

    with pytest.raises(PermissionError):
        sync_workspace_to_mirror(source, mirror)

    assert (mirror / "src" / "plc" / "main.py").read_text("utf-8") == "older\n"
    assert (mirror / BUILD_FAILED_FILE).is_file()


def test_a_sync_that_stops_early_keeps_the_mirrors_failed_build_note(
    tmp_path: Path, monkeypatch
) -> None:
    source = _write_workspace(tmp_path / "active")
    record_generated_plc_source(source)
    mirror = _write_workspace(tmp_path / "Conveyor", main="older\n")
    record_generated_plc_source(mirror)
    (mirror / BUILD_FAILED_FILE).write_text(build_failed_text("ValueError: bridge"), "utf-8")
    _stop_at_nicknames(monkeypatch)

    with pytest.raises(PermissionError):
        sync_workspace_to_mirror(source, mirror)

    assert (mirror / BUILD_FAILED_FILE).is_file()


def test_sync_rejects_overlapping_workspace_paths(tmp_path: Path) -> None:
    source = _write_workspace(tmp_path / "active")

    with pytest.raises(ValueError, match="not inside the active workspace"):
        sync_workspace_to_mirror(source, source / "mirror")
    with pytest.raises(ValueError, match="not inside the active workspace"):
        sync_workspace_to_mirror(source, tmp_path)
    validate_mirror_destination(source, tmp_path / "durable workspace")


def test_directory_info_reports_configuration_and_generation_times(tmp_path: Path) -> None:
    generated = _write_workspace(tmp_path / "active")
    state = generated / "backup" / "generated-source.json"
    state.parent.mkdir()
    state.write_text("{}", encoding="utf-8")
    backup = generated / "backup" / "src" / "plc"
    backup.mkdir(parents=True)
    (backup / "main.py").write_text("proposal\n", encoding="utf-8")
    config = _config(tmp_path, "Example")

    info = get_workspace_directory_info(config, generated)

    assert info.generated_dir == generated.resolve()
    assert info.config_path == config.sidecar_path
    assert info.mirror_dir == config.workspace_path
    assert info.last_regenerated_at is not None
    assert info.last_backup_at is not None

    # A backup made now reports when it was made, not when its files were last edited.
    os.utime(generated / "src" / "plc" / "main.py", (0, 0))
    backup_plc_source(generated)
    taken = plc_backup_time(generated)
    assert taken is not None and taken.year > 1970
    assert get_workspace_directory_info(config, generated).last_backup_at == taken


def _machine_session(monkeypatch) -> ConnectionSession:
    """Return a session on a project whose PLC is named Machine."""
    session = ConnectionSession(ClickConnection("1", 2, "Machine-20260829.ckp"))
    monkeypatch.setattr(session, "plc_name", lambda: "Machine")
    return session


def test_session_pairs_one_matching_plc_workspace(monkeypatch, tmp_path: Path) -> None:
    session = _machine_session(monkeypatch)
    config = _config(tmp_path, "Machine")
    remember_project_sidecar(save_project_workspace_config(config))

    session.load_workspace_pairing(None)

    assert session.pairing == WorkspacePairing(config, [config])
    assert session.workspace_dir == config.workspace_path.resolve()


def test_session_reports_a_missing_matched_workspace(monkeypatch, tmp_path: Path) -> None:
    session = _machine_session(monkeypatch)
    config = _config(tmp_path, "Machine")
    remember_project_sidecar(save_project_workspace_config(config))
    shutil.rmtree(config.workspace_path)

    session.load_workspace_pairing(None)

    assert session.pairing.config is None and session.workspace_dir is None
    assert str(config.workspace_path) in session.pairing.error


def test_session_requires_a_choice_for_unpreferred_duplicate_matches(
    monkeypatch, tmp_path: Path
) -> None:
    session = _machine_session(monkeypatch)
    matches = [_config(tmp_path / "one", "Machine"), _config(tmp_path / "two", "Machine")]
    for config in matches:
        remember_project_sidecar(save_project_workspace_config(config))

    session.load_workspace_pairing(None)

    assert session.pairing.config is None
    assert session.pairing.matches == tuple(matches)
    assert "Several workspaces" in session.pairing.error


def test_a_new_session_pairs_its_own_plc(monkeypatch, tmp_path: Path) -> None:
    config = _config(tmp_path, "Machine")
    remember_project_sidecar(save_project_workspace_config(config))
    monkeypatch.setattr(ConnectionSession, "plc_name", lambda _self: "Machine")
    app = _app(None)

    ConnectionController(app)._open_connection_session(
        ClickConnection("1", 2, "Machine-20260829.ckp")
    )

    assert app._session.pairing.config == config
    assert app._workspace.configured_dir() == config.workspace_path


# -- One folder for all PLCs ---------------------------------------------------------------


def _made(home: Path, plc_name: str, project_file: str) -> ProjectWorkspaceConfig:
    """Make *plc_name*'s workspace in *home*, as the user's Yes to ClickNick's offer does."""
    offer = pair_workspace(plc_name, project_file, home).offer
    assert offer is not None
    return make_home_workspace(offer, project_file)


def test_one_folder_for_all_plcs_offers_the_plc_folder_and_makes_nothing(tmp_path: Path) -> None:
    home = tmp_path / "ClickNick"

    pairing = pair_workspace("Case Packer", "CasePacker.ckp", home)

    workspace = (home / "Case-Packer").resolve()
    assert pairing == WorkspacePairing(offer=ProjectWorkspaceConfig("Case Packer", workspace))
    assert not home.exists()
    assert not _locator_path().exists()


def test_the_offered_workspace_is_made_only_on_yes(tmp_path: Path) -> None:
    home = tmp_path / "ClickNick"
    offer = pair_workspace("Case Packer", "CasePacker.ckp", home).offer

    config = make_home_workspace(offer, "CasePacker.ckp")

    workspace = (home / "Case-Packer").resolve()
    assert config == ProjectWorkspaceConfig("Case Packer", workspace)
    assert sorted(path.name for path in workspace.iterdir()) == [".clicknick.toml"]
    loaded = load_project_workspace_config(workspace / ".clicknick.toml")
    assert loaded.project_files == ("CasePacker.ckp",)
    # The locator knows it, so a later connect pairs it and offers nothing.
    assert find_project_configs("case packer") == [config]
    assert pair_workspace("Case Packer", "CasePacker.ckp", home) == WorkspacePairing(
        config, [config]
    )


def test_a_folder_for_each_plc_offers_nothing(tmp_path: Path) -> None:
    assert pair_workspace("Case Packer", "CasePacker.ckp", None) == WorkspacePairing()
    assert list(tmp_path.iterdir()) == []


def test_a_project_with_no_plc_name_is_offered_only_the_folder_for_all_plcs(
    tmp_path: Path,
) -> None:
    home = tmp_path / "ClickNick"

    assert pair_workspace(None, "NewProject1.ckp", home) == WorkspacePairing(offer_home=home)
    assert pair_workspace("", "NewProject1.ckp", home) == WorkspacePairing(offer_home=home)
    assert pair_workspace(None, "NewProject1.ckp", None) == WorkspacePairing()
    assert not home.exists()
    assert not _locator_path().exists()


def test_one_folder_for_all_plcs_offers_nothing_in_a_folder_that_holds_files(
    tmp_path: Path,
) -> None:
    home = tmp_path / "ClickNick"
    folder = home / "Case-Packer"
    folder.mkdir(parents=True)
    (folder / "notes.txt").write_text("mine\n", encoding="utf-8")

    pairing = pair_workspace("Case Packer", "CasePacker.ckp", home)

    assert pairing.config is None and pairing.offer is None
    assert f"{folder.resolve()} already holds files" in pairing.error
    assert sorted(path.name for path in folder.iterdir()) == ["notes.txt"]
    assert find_project_configs("Case Packer") == []


def test_two_plc_names_that_map_to_one_folder_never_share_it(tmp_path: Path) -> None:
    home = tmp_path / "ClickNick"
    first = _made(home, "Line 1", "Line1.ckp")
    sidecar_text = first.sidecar_path.read_text(encoding="utf-8")

    second = pair_workspace("line-1", "Other.ckp", home)

    assert second.config is None and second.offer is None
    assert 'is the workspace of PLC "Line 1"' in second.error
    assert '"line-1"' in second.error
    assert first.sidecar_path.read_text(encoding="utf-8") == sidecar_text


def test_a_plc_name_that_windows_keeps_for_a_device_is_offered_no_folder(
    tmp_path: Path,
) -> None:
    home = tmp_path / "ClickNick"

    pairing = pair_workspace("NUL", "Nul.ckp", home)

    assert pairing.config is None and pairing.offer is None
    assert "for a device" in pairing.error
    assert not home.exists()


def test_one_folder_for_all_plcs_finds_a_workspace_that_the_locator_does_not_know(
    tmp_path: Path,
) -> None:
    home = tmp_path / "ClickNick"
    carried = ProjectWorkspaceConfig("Conveyor", (home / "Conveyor").resolve(), ("Conveyor.ckp",))
    _write_workspace(carried.workspace_path)
    save_project_workspace_config(carried)
    assert find_project_configs("Conveyor") == []

    pairing = pair_workspace("Conveyor", "Conveyor.ckp", home)

    assert pairing.config == carried
    assert pairing.offer is None
    assert find_project_configs("Conveyor") == [carried]


def test_an_existing_workspace_is_paired_where_it_is(tmp_path: Path) -> None:
    old = ProjectWorkspaceConfig("Conveyor", (tmp_path / "old" / "Conveyor Workspace").resolve())
    old.workspace_path.mkdir(parents=True)
    remember_project_sidecar(save_project_workspace_config(old))
    home = tmp_path / "ClickNick"

    pairing = pair_workspace("Conveyor", "Conveyor.ckp", home)

    assert pairing.config == old
    assert pairing.offer is None
    assert not home.exists()


def test_the_first_connection_records_the_project_file_in_an_older_sidecar(
    tmp_path: Path,
) -> None:
    old = ProjectWorkspaceConfig("Conveyor", (tmp_path / "Conveyor Workspace").resolve())
    old.workspace_path.mkdir()
    remember_project_sidecar(save_project_workspace_config(old))

    pairing = pair_workspace("Conveyor", "Conveyor.ckp", None)

    assert pairing.config == old
    assert pairing.unconfirmed is None
    assert pairing.config.project_files == ("Conveyor.ckp",)
    assert load_project_workspace_config(old.sidecar_path).project_files == ("Conveyor.ckp",)


def test_another_project_file_with_the_same_plc_name_waits_for_an_answer(
    tmp_path: Path,
) -> None:
    home = tmp_path / "ClickNick"
    first = _made(home, "Conveyor", "Conveyor.ckp")
    text = first.sidecar_path.read_text(encoding="utf-8")

    pairing = pair_workspace("Conveyor", "Conveyor-Copy.ckp", home)

    assert pairing.config is None and pairing.offer is None
    assert pairing.unconfirmed == first
    assert first.sidecar_path.read_text(encoding="utf-8") == text
    # The project file names are compared as Windows compares them.
    assert pair_workspace("Conveyor", "CONVEYOR.CKP", home).config == first


def test_the_workspace_that_names_the_project_file_is_paired_among_several(
    tmp_path: Path,
) -> None:
    first = ProjectWorkspaceConfig("Conveyor", (tmp_path / "a").resolve(), ("A.ckp",))
    second = ProjectWorkspaceConfig("Conveyor", (tmp_path / "b").resolve(), ("B.ckp",))
    for config in (first, second):
        config.workspace_path.mkdir()
        remember_project_sidecar(save_project_workspace_config(config), preferred_for="Conveyor")

    assert pair_workspace("Conveyor", "A.ckp", None).config == first
    assert pair_workspace("Conveyor", "B.ckp", None).config == second


def test_a_workspace_being_built_is_not_made(tmp_path: Path) -> None:
    home = tmp_path / "ClickNick"
    offer = pair_workspace("Conveyor", "Conveyor.ckp", home).offer
    acquired = threading.Event()
    release = threading.Event()

    def build() -> None:
        with workspace_writing(home / "Conveyor"):
            acquired.set()
            release.wait(5)

    worker = threading.Thread(target=build)
    worker.start()
    try:
        assert acquired.wait(5)
        with pytest.raises(ValueError, match="rebuilding"):
            make_home_workspace(offer, "Conveyor.ckp")
    finally:
        release.set()
        worker.join()

    assert not (home / "Conveyor" / ".clicknick.toml").exists()


def test_files_that_arrive_after_the_offer_are_left_alone(tmp_path: Path) -> None:
    home = tmp_path / "ClickNick"
    offer = pair_workspace("Conveyor", "Conveyor.ckp", home).offer
    # The user saves a file into the folder while the question is open.
    folder = home / "Conveyor"
    folder.mkdir(parents=True)
    (folder / "notes.txt").write_text("mine\n", encoding="utf-8")

    with pytest.raises(ValueError, match="already holds files"):
        make_home_workspace(offer, "Conveyor.ckp")

    assert sorted(path.name for path in folder.iterdir()) == ["notes.txt"]


def test_files_that_arrive_after_the_check_under_the_lock_are_left_alone(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    folder = home / "Conveyor"
    offer = pair_workspace("Conveyor", "Conveyor.ckp", home).offer
    checks = []

    def holds_files(path: Path) -> bool:
        held = path.exists() and any(path.iterdir())
        if not checks:
            # The user saves a file into the folder just after the first check.
            folder.mkdir(parents=True)
            (folder / "notes.txt").write_text("mine\n", encoding="utf-8")
        checks.append(path)
        return held

    monkeypatch.setattr("clicknick.services.workspace_mirror.folder_holds_files", holds_files)

    with pytest.raises(ValueError, match="already holds files"):
        make_home_workspace(offer, "Conveyor.ckp")

    assert len(checks) == 2
    assert sorted(path.name for path in folder.iterdir()) == ["notes.txt"]


def test_a_session_waiting_for_an_answer_starts_no_build(tmp_path: Path) -> None:
    config = ProjectWorkspaceConfig("Conveyor", tmp_path, ("Conveyor.ckp",))
    session = ConnectionSession(ClickConnection("1", 2, "Other.ckp"), has_database=True)
    session.pairing = WorkspacePairing(None, [config], unconfirmed=config)
    session._analysis_paths = MagicMock()

    session.start_analysis(MagicMock())

    session._analysis_paths.assert_not_called()
    assert "waiting for you" in no_workspace_reason(session)


def _sharing_app(monkeypatch, tmp_path: Path, answer: bool):
    """Return (app, session, first) where *session* waits to share *first*'s workspace."""
    home = tmp_path / "ClickNick"
    first = _made(home, "Conveyor", "Conveyor.ckp")
    monkeypatch.setattr(ConnectionSession, "plc_name", lambda _self: "Conveyor")
    monkeypatch.setattr(
        "clicknick.workspace_controller.messagebox.askyesno", MagicMock(return_value=answer)
    )
    app = _app(None, WorkspaceHome(home))
    ConnectionController(app)._open_connection_session(ClickConnection("1", 2, "Conveyor-Copy.ckp"))
    return app, app._session, first


def test_connect_asks_whether_another_project_file_uses_the_workspace(
    monkeypatch, tmp_path: Path
) -> None:
    app, session, first = _sharing_app(monkeypatch, tmp_path, answer=True)
    assert session.pairing.unconfirmed == first
    (ask,) = app.root.after_idle.call_args.args

    ask()

    assert session.pairing.config == first
    assert session.pairing.unconfirmed is None
    assert load_project_workspace_config(first.sidecar_path).project_files == (
        "Conveyor.ckp",
        "Conveyor-Copy.ckp",
    )
    app._start_analysis_build.assert_called_once_with()


def test_no_leaves_the_other_project_on_the_temporary_workspace(
    monkeypatch, tmp_path: Path
) -> None:
    app, session, first = _sharing_app(monkeypatch, tmp_path, answer=False)
    text = first.sidecar_path.read_text(encoding="utf-8")
    (ask,) = app.root.after_idle.call_args.args

    ask()

    assert session.pairing.config is None
    assert session.pairing.unconfirmed is None
    assert session.pairing.matches == (first,)
    assert "View/Setup Workspace" in session.pairing.error
    assert first.sidecar_path.read_text(encoding="utf-8") == text
    app.settings.set_workspace_home.assert_not_called()
    app._start_analysis_build.assert_called_once_with()


def test_the_question_is_dropped_when_the_project_closed_first(monkeypatch, tmp_path: Path) -> None:
    app, session, first = _sharing_app(monkeypatch, tmp_path, answer=True)
    (ask,) = app.root.after_idle.call_args.args
    session.close()
    app._session = None

    ask()

    assert load_project_workspace_config(first.sidecar_path).project_files == ("Conveyor.ckp",)
    app._start_analysis_build.assert_not_called()


# -- The question whether to add the PLC to the folder for all PLCs -----------------------


def _connect(
    monkeypatch,
    tmp_path: Path,
    home: WorkspaceHome | None,
    *,
    answer: bool = True,
    plc_name: str = "Conveyor",
) -> tuple[ClickNickApp, MagicMock]:
    """Connect a project of PLC *plc_name*. *home* is the app's answer to where workspaces go.

    Return (app, askyesno). *answer* is the user's answer to every yes/no question.
    """
    monkeypatch.setattr(ConnectionSession, "plc_name", lambda _self: plc_name)
    askyesno = MagicMock(return_value=answer)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askyesno", askyesno)
    app = _app(None, home)
    ConnectionController(app)._open_connection_session(ClickConnection("1", 2, f"{plc_name}.ckp"))
    return app, askyesno


def test_connect_asks_once_whether_to_add_the_plc_to_the_folder_for_all_plcs(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home))
    session = app._session
    workspace = (home / "Conveyor").resolve()
    assert session.pairing.offer == ProjectWorkspaceConfig("Conveyor", workspace)
    assert not home.exists()
    (ask,) = app.root.after_idle.call_args.args

    ask()

    askyesno.assert_called_once()
    title, question = askyesno.call_args.args
    assert title == "Workspace"
    assert question.startswith('Add PLC "Conveyor" to your workspace folder?')
    assert str(workspace) in question
    # Yes makes the workspace and the project uses it.
    assert session.pairing.config == ProjectWorkspaceConfig("Conveyor", workspace)
    assert load_project_workspace_config(workspace / ".clicknick.toml").project_files == (
        "Conveyor.ckp",
    )
    assert find_project_configs("Conveyor") == [session.pairing.config]
    app._start_analysis_build.assert_called_once_with()
    assert app.root.after_idle.call_count == 1


def test_yes_after_a_build_copies_the_temporary_workspace_in(monkeypatch, tmp_path: Path) -> None:
    home = tmp_path / "ClickNick"
    app, _askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home))
    session = app._session
    session.has_database = True
    temporary = tmp_path / "pyrung_project"
    _publish_generated_project(_generated(tmp_path / "g0", "generated\n"), temporary)
    app._workspace.source_dir = MagicMock(return_value=temporary)
    (ask,) = app.root.after_idle.call_args.args

    ask()

    workspace = (home / "Conveyor").resolve()
    assert session.pairing.config == ProjectWorkspaceConfig("Conveyor", workspace)
    assert (workspace / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "generated\n"
    app._start_analysis_build.assert_called_once_with()


def test_no_keeps_the_temporary_workspace_and_writes_nothing(monkeypatch, tmp_path: Path) -> None:
    home = tmp_path / "ClickNick"
    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home), answer=False)
    session = app._session
    (ask,) = app.root.after_idle.call_args.args

    ask()

    askyesno.assert_called_once()
    assert session.pairing.config is None
    assert session.pairing.error is None
    assert not home.exists()
    assert not _locator_path().exists()
    app.settings.set_workspace_home.assert_not_called()
    app._start_analysis_build.assert_not_called()


def test_no_is_not_saved_and_the_next_connection_asks_again(monkeypatch, tmp_path: Path) -> None:
    home = tmp_path / "ClickNick"
    app, _askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home), answer=False)
    (ask,) = app.root.after_idle.call_args.args
    ask()

    again, _askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home), answer=False)

    assert again._session.pairing.offer is not None
    again.root.after_idle.assert_called_once()


def test_a_folder_for_each_plc_asks_nothing_at_connect(monkeypatch, tmp_path: Path) -> None:
    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome())

    assert app._session.pairing == WorkspacePairing()
    app.root.after_idle.assert_not_called()


def test_nothing_is_asked_before_the_user_chose_where_workspaces_go(
    monkeypatch, tmp_path: Path
) -> None:
    app, _askyesno = _connect(monkeypatch, tmp_path, None)

    assert app._session.pairing == WorkspacePairing()
    app.root.after_idle.assert_not_called()


def test_a_plc_with_a_workspace_is_not_asked(monkeypatch, tmp_path: Path) -> None:
    home = tmp_path / "ClickNick"
    old = ProjectWorkspaceConfig("Conveyor", (tmp_path / "old").resolve(), ("Conveyor.ckp",))
    old.workspace_path.mkdir()
    remember_project_sidecar(save_project_workspace_config(old), preferred_for="Conveyor")

    app, _askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home))

    assert app._session.pairing == WorkspacePairing(old, [old])
    app.root.after_idle.assert_not_called()
    assert not home.exists()


def test_the_question_is_dropped_when_the_project_changed_before_it_opened(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home))
    (ask,) = app.root.after_idle.call_args.args
    app._session.close()
    app._session = ConnectionSession(ClickConnection("1", 2, "Mixer.ckp"))

    ask()

    askyesno.assert_not_called()
    assert not home.exists()


def test_yes_is_dropped_when_the_project_changed_while_the_question_was_open(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home))
    session = app._session
    (ask,) = app.root.after_idle.call_args.args

    def change_project(*_args, **_kwargs) -> bool:
        session.close()
        app._session = ConnectionSession(ClickConnection("1", 2, "Mixer.ckp"))
        return True

    askyesno.side_effect = change_project

    ask()

    assert session.pairing.config is None
    assert not home.exists()
    app._start_analysis_build.assert_not_called()


def test_yes_shows_why_when_the_folder_got_files_while_the_question_was_open(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home))
    session = app._session
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)
    (home / "Conveyor").mkdir(parents=True)
    (home / "Conveyor" / "notes.txt").write_text("mine\n", encoding="utf-8")
    (ask,) = app.root.after_idle.call_args.args

    ask()

    assert "already holds files" in showerror.call_args.args[1]
    assert session.pairing.config is None and session.pairing.offer is None
    assert "already holds files" in app._workspace.pairing.error
    assert sorted(path.name for path in (home / "Conveyor").iterdir()) == ["notes.txt"]


def _open_setup(monkeypatch, app) -> MagicMock:
    """Open Workspace setup with its window replaced by a mock, and return the mock.

    ``window.show`` records each SetupView that the window was asked to show.
    """
    window = MagicMock()
    monkeypatch.setattr(
        "clicknick.views.workspace_setup_window.WorkspaceSetupWindow",
        MagicMock(return_value=window),
    )
    app._workspace.open_setup_window()
    return window


def _shown(window: MagicMock):
    """Return the last SetupView that the mocked Workspace setup window showed."""
    return window.show.call_args.args[0]


def test_the_first_setup_asks_where_new_workspaces_go_and_then_to_add_the_plc(
    monkeypatch, tmp_path: Path
) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Conveyor.ckp"))
    monkeypatch.setattr(session, "plc_name", lambda: "Conveyor")
    app = _app(session, None)
    app._workspace._ensure_plc_name = MagicMock(return_value="Conveyor")
    home = tmp_path / "ClickNick"
    ask = MagicMock(return_value=WorkspaceHome(home))
    monkeypatch.setattr("clicknick.views.workspace_home_dialog.ask_workspace_home", ask)
    askyesno = MagicMock(return_value=False)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askyesno", askyesno)

    window = _open_setup(monkeypatch, app)

    ask.assert_called_once_with(app.root, None)
    app.settings.set_workspace_home.assert_called_once_with(WorkspaceHome(home))
    # The choice asks at once whether to add the PLC. After No, the window offers it.
    askyesno.assert_called_once()
    assert askyesno.call_args.args[1].startswith('Add PLC "Conveyor" to your workspace folder?')
    offer = ProjectWorkspaceConfig("Conveyor", (home / "Conveyor").resolve())
    assert session.pairing.config is None
    assert session.pairing.offer == offer
    assert session.pending_workspace is None
    shown = _shown(window)
    assert shown.add_button == "Add to ClickNick folder"
    assert shown.add_detail == f"Makes {offer.workspace_path}"
    assert not home.exists()
    assert session.setup_window is window.window


def test_closing_the_first_question_opens_setup_as_before(monkeypatch, tmp_path: Path) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Conveyor.ckp"))
    monkeypatch.setattr(session, "plc_name", lambda: "Conveyor")
    app = _app(session, None)
    app._workspace._ensure_plc_name = MagicMock(return_value="Conveyor")
    monkeypatch.setattr(
        "clicknick.views.workspace_home_dialog.ask_workspace_home", MagicMock(return_value=None)
    )

    _open_setup(monkeypatch, app)

    app.settings.set_workspace_home.assert_not_called()
    assert session.pairing == WorkspacePairing()
    assert session.setup_window is not None


def test_setup_asks_nothing_once_the_user_has_chosen(monkeypatch) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Conveyor.ckp"))
    app = _app(session, WorkspaceHome())
    app._workspace._ensure_plc_name = MagicMock(return_value="Conveyor")
    ask = MagicMock()
    monkeypatch.setattr("clicknick.views.workspace_home_dialog.ask_workspace_home", ask)

    _open_setup(monkeypatch, app)

    ask.assert_not_called()


# -- A workspace on a drive that is not connected ------------------------------------------


def _workspace_on_a_stick(tmp_path: Path) -> tuple[Path, ProjectWorkspaceConfig]:
    """Return (stick, config) for Line1's preferred workspace, on a USB stick."""
    stick = tmp_path / "stick"
    config = ProjectWorkspaceConfig("Line1", (stick / "Line1 Workspace").resolve())
    (config.workspace_path / "tests").mkdir(parents=True)
    (config.workspace_path / "tests" / "test_mine.py").write_text("x\n", encoding="utf-8")
    remember_project_sidecar(save_project_workspace_config(config), preferred_for="Line1")
    return stick, config


def test_another_plc_connecting_keeps_a_workspace_on_a_stick_that_is_out(
    tmp_path: Path,
) -> None:
    stick, config = _workspace_on_a_stick(tmp_path)
    home = tmp_path / "ClickNick"
    stick.rename(tmp_path / "stick_out")

    # The locator records the stick's workspace as Line1's, so it stops no offer to Conveyor.
    _made(home, "Conveyor", "Conveyor.ckp")

    (tmp_path / "stick_out").rename(stick)
    pairing = pair_workspace("Line1", "Line1.ckp", home)
    assert pairing.config == config
    assert pairing.offer is None
    assert not (home / "Line1").exists()


def test_a_plc_whose_workspace_folder_is_missing_is_offered_no_other(tmp_path: Path) -> None:
    stick, config = _workspace_on_a_stick(tmp_path)
    home = tmp_path / "ClickNick"
    stick.rename(tmp_path / "stick_out")

    pairing = pair_workspace("Line1", "Line1.ckp", home)

    assert pairing.config is None and pairing.offer is None
    assert pairing.error == (
        'ClickNick cannot reach the workspace of PLC "Line1". The folder '
        f"{config.workspace_path} does not exist. If you moved the workspace, click Find "
        "Existing... in Workspace > View/Setup Workspace and pick its folder. To use another "
        "folder, click Choose Folder... there."
    )
    assert not home.exists()
    (tmp_path / "stick_out").rename(stick)
    assert pair_workspace("Line1", "Line1.ckp", home).config == config


@pytest.mark.parametrize("held_open", [False, True], ids=["missing", "cannot be read"])
def test_a_plc_whose_workspace_drive_is_not_connected_is_offered_no_other(
    monkeypatch, tmp_path: Path, held_open: bool
) -> None:
    stick, config = _workspace_on_a_stick(tmp_path)
    home = tmp_path / "ClickNick"
    if held_open:
        # A network share that is gone may fail with an error other than "not found".
        _hold_open(monkeypatch, config.sidecar_path)
    else:
        stick.rename(tmp_path / "stick_out")
    drive = config.workspace_path.drive
    monkeypatch.setattr(
        "clicknick.services.workspace_mirror.drive_is_connected", lambda _path: False
    )

    pairing = pair_workspace("Line1", "Line1.ckp", home)

    assert pairing.config is None and pairing.offer is None
    assert pairing.error == (
        f'ClickNick cannot reach the workspace of PLC "Line1". The folder '
        f"{config.workspace_path} is on drive {drive}. Drive {drive} is not connected. "
        f"Connect drive {drive}, then click Find Existing... in Workspace > View/Setup "
        "Workspace. To use another folder, click Choose Folder... there."
    )
    assert not home.exists()


def test_a_workspace_on_a_network_share_names_the_share(monkeypatch) -> None:
    monkeypatch.setattr(
        "clicknick.services.workspace_mirror.drive_is_connected", lambda _path: False
    )
    sidecar = Path(r"\\plant-server\plc\Line1\.clicknick.toml")

    message = unreachable_message("Line1", sidecar, recorded=True)

    assert r"is on the network share \\plant-server\plc. " in message
    assert r"The network share \\plant-server\plc is not connected." in message
    assert r"Connect the network share \\plant-server\plc, then" in message


def test_a_connected_drive_counts_as_connected(tmp_path: Path) -> None:
    assert drive_is_connected(tmp_path / "no" / "such" / "folder")


def test_a_workspace_folder_that_lost_its_sidecar_is_named(tmp_path: Path) -> None:
    _stick, config = _workspace_on_a_stick(tmp_path)
    config.sidecar_path.unlink()

    pairing = pair_workspace("Line1", "Line1.ckp", tmp_path / "ClickNick")

    assert pairing.offer is None
    assert f"The folder {config.workspace_path} holds no .clicknick.toml." in pairing.error


def test_a_workspace_that_is_not_the_preferred_one_counts_too(tmp_path: Path) -> None:
    """The locator records the PLC name of each sidecar, so it knows whose workspace is out."""
    stick = tmp_path / "stick"
    config = ProjectWorkspaceConfig("Line1", (stick / "Line1").resolve())
    config.workspace_path.mkdir(parents=True)
    remember_project_sidecar(save_project_workspace_config(config))
    stick.rename(tmp_path / "stick_out")

    pairing = pair_workspace("Line1", "Line1.ckp", tmp_path / "ClickNick")

    assert pairing.config is None and pairing.offer is None
    assert 'cannot reach the workspace of PLC "Line1"' in pairing.error
    assert not (tmp_path / "ClickNick").exists()


def _locator_of_0_30_0(*sidecars: Path, preferred: dict[str, Path]) -> None:
    """Write a locator as 0.30.0 did: the list and the preferred workspaces, no PLC names."""
    _locator_path().parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "sidecars": [str(path) for path in sidecars],
        "preferred": {key: str(path) for key, path in preferred.items()},
    }
    _locator_path().write_text(json.dumps(payload), encoding="utf-8")


def _two_workspaces_of_0_30_0(tmp_path: Path) -> tuple[Path, Path]:
    """Return the sidecars of Line1 and Retired, which a locator of 0.30.0 lists."""
    sidecars = []
    for name in ("Line1", "Retired"):
        folder = tmp_path / "ws" / f"{name} Workspace"
        folder.mkdir(parents=True)
        sidecars.append(save_project_workspace_config(ProjectWorkspaceConfig(name, folder)))
    return sidecars[0], sidecars[1]


def test_another_plcs_preferred_workspace_that_is_missing_stops_no_offer(tmp_path: Path) -> None:
    line1, retired = _two_workspaces_of_0_30_0(tmp_path)
    _locator_of_0_30_0(line1, retired, preferred={"line1": line1, "retired": retired})
    shutil.rmtree(retired.parent)
    home = tmp_path / "ClickNick"

    pairing = pair_workspace("Conveyor", "Conveyor.ckp", home)

    assert pairing.offer == ProjectWorkspaceConfig("Conveyor", (home / "Conveyor").resolve())
    assert pairing.error is None


def test_a_connect_records_the_plc_name_of_each_workspace_in_an_older_locator(
    tmp_path: Path,
) -> None:
    line1, retired = _two_workspaces_of_0_30_0(tmp_path)
    _locator_of_0_30_0(line1, retired, preferred={})
    home = tmp_path / "ClickNick"

    assert pair_workspace("Line1", "Line1.ckp", home).config is not None

    names = json.loads(_locator_path().read_text(encoding="utf-8"))["plc_names"]
    assert names == {str(line1): "Line1", str(retired): "Retired"}
    # Retired's workspace is deleted later. The locator says whose it was, so it stops no
    # offer for another PLC.
    shutil.rmtree(retired.parent)
    pairing = pair_workspace("Conveyor", "Conveyor.ckp", home)
    assert pairing.offer is not None
    assert pairing.error is None
    assert str(retired) in json.loads(_locator_path().read_text(encoding="utf-8"))["sidecars"]


def test_a_missing_workspace_that_the_locator_names_no_plc_for_stops_the_offer(
    tmp_path: Path,
) -> None:
    stick, config = _workspace_on_a_stick(tmp_path)
    # 0.30.0 wrote the locator, so it does not say whose workspace is on the stick.
    locator = json.loads(_locator_path().read_text(encoding="utf-8"))
    locator.pop("plc_names")
    locator["preferred"] = {}
    _locator_path().write_text(json.dumps(locator), encoding="utf-8")
    stick.rename(tmp_path / "stick_out")
    home = tmp_path / "ClickNick"

    pairing = pair_workspace("Conveyor", "Conveyor.ckp", home)

    assert pairing.config is None and pairing.offer is None
    assert pairing.error.startswith(
        'ClickNick cannot reach a workspace that may belong to PLC "Conveyor". The folder '
        f"{config.workspace_path} does not exist."
    )
    assert not home.exists()


def test_workspace_setup_still_forgets_a_workspace_that_is_gone(tmp_path: Path) -> None:
    stick, _config = _workspace_on_a_stick(tmp_path)
    kept = ProjectWorkspaceConfig("Conveyor", (tmp_path / "Conveyor").resolve())
    kept.workspace_path.mkdir()
    stick.rename(tmp_path / "stick_out")

    remember_project_sidecar(save_project_workspace_config(kept))

    (tmp_path / "stick_out").rename(stick)
    assert find_project_configs("Line1") == []


def test_opening_setup_offers_no_workspace_while_the_old_one_is_out(
    monkeypatch, tmp_path: Path
) -> None:
    stick, config = _workspace_on_a_stick(tmp_path)
    stick.rename(tmp_path / "stick_out")
    session = ConnectionSession(ClickConnection("1", 2, "Line1.ckp"), has_database=True)
    monkeypatch.setattr(session, "plc_name", lambda: "Line1")
    home = tmp_path / "ClickNick"
    app = _app(session, WorkspaceHome(home))
    app._workspace._ensure_plc_name = MagicMock(return_value="Line1")

    _open_setup(monkeypatch, app)

    assert session.pairing.config is None and session.pairing.offer is None
    assert "cannot reach the workspace" in session.pairing.error
    assert session.pending_workspace is None
    assert not home.exists()
    (tmp_path / "stick_out").rename(stick)
    assert find_project_configs("Line1") == [config]


def _locator_path() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "ClickNick" / "project-sidecars.json"


def test_a_workspace_that_setup_dropped_while_its_stick_was_out_is_paired_again(
    tmp_path: Path,
) -> None:
    stick, config = _workspace_on_a_stick(tmp_path)
    stick.rename(tmp_path / "stick_out")
    # Workspace setup applies a workspace for another PLC and drops the stick's sidecar.
    other = ProjectWorkspaceConfig("Conveyor", (tmp_path / "Conveyor").resolve())
    other.workspace_path.mkdir()
    remember_project_sidecar(save_project_workspace_config(other), preferred_for="Conveyor")
    (tmp_path / "stick_out").rename(stick)
    home = tmp_path / "ClickNick"

    pairing = pair_workspace("Line1", "Line1.ckp", home)

    assert pairing.config == config
    assert pairing.offer is None
    assert not home.exists()
    assert find_project_configs("Line1") == [config]


def test_a_workspace_that_an_older_clicknick_dropped_is_paired_again(tmp_path: Path) -> None:
    _stick, config = _workspace_on_a_stick(tmp_path)
    # 0.30.0 writes no plc_names, and it dropped the sidecar while the stick was out.
    locator = json.loads(_locator_path().read_text(encoding="utf-8"))
    locator.pop("plc_names")
    locator["sidecars"] = []
    _locator_path().write_text(json.dumps(locator), encoding="utf-8")
    home = tmp_path / "ClickNick"

    pairing = pair_workspace("Line1", "Line1.ckp", home)

    assert pairing.config == config
    assert pairing.offer is None
    assert not home.exists()


def test_opening_setup_pairs_a_dropped_workspace_instead_of_offering_one(
    monkeypatch, tmp_path: Path
) -> None:
    _stick, config = _workspace_on_a_stick(tmp_path)
    locator = json.loads(_locator_path().read_text(encoding="utf-8"))
    locator["sidecars"] = []
    _locator_path().write_text(json.dumps(locator), encoding="utf-8")
    session = ConnectionSession(ClickConnection("1", 2, "Line1.ckp"), has_database=True)
    monkeypatch.setattr(session, "plc_name", lambda: "Line1")
    home = tmp_path / "ClickNick"
    app = _app(session, WorkspaceHome(home))
    app._workspace._ensure_plc_name = MagicMock(return_value="Line1")

    _open_setup(monkeypatch, app)

    assert session.pairing.config == config
    assert not home.exists()
    app._start_analysis_build.assert_called_once_with()


def test_making_the_offered_workspace_keeps_other_missing_ones(monkeypatch, tmp_path: Path) -> None:
    stick, line1 = _workspace_on_a_stick(tmp_path)
    stick.rename(tmp_path / "stick_out")
    home = tmp_path / "ClickNick"
    app, _askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home))
    (ask,) = app.root.after_idle.call_args.args

    ask()

    assert app._session.pairing.config is not None
    locator = json.loads(_locator_path().read_text(encoding="utf-8"))
    assert str(line1.sidecar_path) in locator["sidecars"]


# -- Recording the project file ------------------------------------------------------------


def test_an_older_sidecar_that_cannot_take_the_file_name_asks_before_sharing(
    tmp_path: Path,
) -> None:
    old = ProjectWorkspaceConfig("Conveyor", (tmp_path / "Conveyor Workspace").resolve())
    old.workspace_path.mkdir()
    remember_project_sidecar(save_project_workspace_config(old))
    acquired = threading.Event()
    release = threading.Event()

    def build() -> None:
        with workspace_writing(old.workspace_path):
            acquired.set()
            release.wait(5)

    worker = threading.Thread(target=build)
    worker.start()
    try:
        assert acquired.wait(5)
        pairing = pair_workspace("Conveyor", "Conveyor.ckp", None)
    finally:
        release.set()
        worker.join()

    assert pairing.config is None
    assert pairing.unconfirmed == old
    assert load_project_workspace_config(old.sidecar_path).project_files == ()


def _read_before_the_change(monkeypatch, config: ProjectWorkspaceConfig) -> None:
    """Make the pairing read *config*'s sidecar as it is now, whatever is written to it later.

    ``record_project_file`` reads the sidecar again under the workspace's lock, and reads
    what is on the disk then.
    """
    import clicknick.services.workspace_mirror as workspace_mirror

    before = load_project_workspace_config(config.sidecar_path)
    read = workspace_mirror.read_sidecar

    def read_as_before(sidecar: Path) -> ProjectWorkspaceConfig | None:
        return before if sidecar == config.sidecar_path else read(sidecar)

    monkeypatch.setattr(workspace_mirror, "read_sidecar", read_as_before)


def test_the_first_project_file_recorded_meanwhile_is_not_shared_unasked(
    monkeypatch, tmp_path: Path
) -> None:
    old = ProjectWorkspaceConfig("Conveyor", (tmp_path / "Conveyor Workspace").resolve())
    old.workspace_path.mkdir()
    remember_project_sidecar(save_project_workspace_config(old))
    # Another ClickNick records its project file after this one read the sidecar.
    _read_before_the_change(monkeypatch, old)
    save_project_workspace_config(old.with_project_file("Conveyor.ckp"))

    pairing = pair_workspace("Conveyor", "Conveyor-Copy.ckp", None)

    assert pairing.config is None
    assert pairing.unconfirmed.project_files == ("Conveyor.ckp",)
    assert load_project_workspace_config(old.sidecar_path).project_files == ("Conveyor.ckp",)


def test_yes_keeps_a_project_file_recorded_since_the_question_opened(
    monkeypatch, tmp_path: Path
) -> None:
    app, session, first = _sharing_app(monkeypatch, tmp_path, answer=True)
    save_project_workspace_config(first.with_project_file("Conveyor-Spare.ckp"))
    (ask,) = app.root.after_idle.call_args.args

    ask()

    assert load_project_workspace_config(first.sidecar_path).project_files == (
        "Conveyor.ckp",
        "Conveyor-Spare.ckp",
        "Conveyor-Copy.ckp",
    )
    assert session.pairing.config.project_files == (
        "Conveyor.ckp",
        "Conveyor-Spare.ckp",
        "Conveyor-Copy.ckp",
    )


def test_yes_is_refused_when_the_workspace_now_belongs_to_another_plc(
    monkeypatch, tmp_path: Path
) -> None:
    app, session, first = _sharing_app(monkeypatch, tmp_path, answer=True)
    # The folder now holds the workspace of another PLC.
    save_project_workspace_config(ProjectWorkspaceConfig("Mixer", first.workspace_path))
    text = first.sidecar_path.read_text(encoding="utf-8")
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)
    session.use_workspace = MagicMock()
    (ask,) = app.root.after_idle.call_args.args

    ask()

    session.use_workspace.assert_not_called()
    assert 'is now the workspace of PLC "Mixer"' in showerror.call_args.args[1]
    assert session.pairing.config is None
    assert session.pairing.unconfirmed is None
    assert "temporary workspace" in session.pairing.error
    assert first.sidecar_path.read_text(encoding="utf-8") == text
    app._start_analysis_build.assert_called_once_with()


def test_connect_pairs_nothing_when_the_workspace_now_belongs_to_another_plc(
    monkeypatch, tmp_path: Path
) -> None:
    old = ProjectWorkspaceConfig("Conveyor", (tmp_path / "Conveyor Workspace").resolve())
    old.workspace_path.mkdir()
    remember_project_sidecar(save_project_workspace_config(old))
    # The folder becomes the workspace of another PLC after this ClickNick read the sidecar.
    _read_before_the_change(monkeypatch, old)
    save_project_workspace_config(ProjectWorkspaceConfig("Mixer", old.workspace_path))

    pairing = pair_workspace("Conveyor", "Conveyor.ckp", tmp_path / "ClickNick")

    assert pairing.config is None
    assert pairing.unconfirmed is None
    assert pairing.offer is None
    assert 'is now the workspace of PLC "Mixer"' in pairing.error
    assert not (tmp_path / "ClickNick").exists()


def test_the_question_says_when_no_project_file_was_recorded(monkeypatch, tmp_path: Path) -> None:
    old = ProjectWorkspaceConfig("Conveyor", (tmp_path / "Conveyor Workspace").resolve())
    old.workspace_path.mkdir()
    save_project_workspace_config(old)
    session = ConnectionSession(ClickConnection("1", 2, "Conveyor.ckp"))
    session.pairing = WorkspacePairing(None, [old], unconfirmed=old)
    session.use_workspace = MagicMock()
    app = _app(session)
    askyesno = MagicMock(return_value=True)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askyesno", askyesno)

    app._workspace.ask_to_share_workspace(session)

    assert "could not record which project uses the workspace" in askyesno.call_args.args[1]
    session.use_workspace.assert_called_once_with(old.with_project_file("Conveyor.ckp"))
    assert load_project_workspace_config(old.sidecar_path).project_files == ("Conveyor.ckp",)


# -- Two ClickNicks and the sidecar's text -------------------------------------------------


def test_a_sidecar_is_created_only_if_it_does_not_exist(tmp_path: Path) -> None:
    config = ProjectWorkspaceConfig("Conveyor", tmp_path)
    save_project_workspace_config(config, create=True)

    with pytest.raises(FileExistsError):
        save_project_workspace_config(ProjectWorkspaceConfig("Mixer", tmp_path), create=True)

    assert load_project_workspace_config(config.sidecar_path) == config
    assert sorted(path.name for path in tmp_path.iterdir()) == [".clicknick.toml"]


@pytest.mark.parametrize("other_plc", ["Line 1", "line-1"], ids=["same", "other"])
def test_a_sidecar_that_another_clicknick_made_first_is_not_replaced(
    monkeypatch, tmp_path: Path, other_plc: str
) -> None:
    home = tmp_path / "ClickNick"
    folder = home / "Line-1"
    offer = pair_workspace("Line 1", "Line1.ckp", home).offer
    save = save_project_workspace_config

    def save_after_the_other(config: ProjectWorkspaceConfig, *, create: bool = False) -> Path:
        if create:
            save(ProjectWorkspaceConfig(other_plc, folder, ("Other.ckp",)))
        return save(config, create=create)

    monkeypatch.setattr(
        "clicknick.services.workspace_mirror.save_project_workspace_config", save_after_the_other
    )

    with pytest.raises(ValueError, match="became a workspace while ClickNick asked"):
        make_home_workspace(offer, "Line1.ckp")

    on_disk = load_project_workspace_config(folder / ".clicknick.toml")
    assert on_disk.plc_name == other_plc
    assert on_disk.project_files == ("Other.ckp",)


def test_any_project_file_name_reads_back(tmp_path: Path) -> None:
    names = (
        "Café Line.ckp",
        "Odd\x7fName.ckp",
        'Quote"And\\Slash.ckp',
        "Tab\tAnd\nNewline.ckp",
        "Line\U0001f600.ckp",
    )
    config = ProjectWorkspaceConfig("Conveyor", tmp_path, names)

    save_project_workspace_config(config)

    assert load_project_workspace_config(config.sidecar_path).project_files == names


def test_connect_records_a_project_file_name_outside_the_basic_plane_readably(
    tmp_path: Path,
) -> None:
    """TOML has no surrogate escapes, so the sidecar must hold such a character as it is."""
    old = ProjectWorkspaceConfig("Line1", (tmp_path / "Line1 Workspace").resolve())
    old.workspace_path.mkdir()
    remember_project_sidecar(save_project_workspace_config(old), preferred_for="Line1")

    pairing = pair_workspace("Line1", "Line\U0001f600.ckp", None)

    assert pairing.config is not None
    assert load_project_workspace_config(old.sidecar_path).project_files == ("Line\U0001f600.ckp",)
    assert pair_workspace("Line1", "Line\U0001f600.ckp", tmp_path / "ClickNick").config


# -- A build running when the user says Yes ------------------------------------------------


def _building_app(monkeypatch, tmp_path: Path) -> tuple[ClickNickApp, ConnectionSession]:
    """Return (app, session) for Conveyor while its first build writes the temporary workspace.

    The session waits for the answer to ClickNick's offer of a workspace in ``ClickNick``.
    """
    from clicknick.services.analysis_service import AnalysisStatus

    home = tmp_path / "ClickNick"
    app, _askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home))
    session = app._session
    session.has_database = True
    temporary = tmp_path / "pyrung_project"
    _publish_generated_project(_generated(tmp_path / "g0", "generated\n"), temporary)
    session.analysis = MagicMock(status=AnalysisStatus.BUILDING)
    app._workspace.source_dir = MagicMock(return_value=temporary)
    return app, session


def test_yes_during_the_first_build_waits_for_it(monkeypatch, tmp_path: Path) -> None:
    from clicknick.services.analysis_service import AnalysisStatus

    app, session = _building_app(monkeypatch, tmp_path)
    home = tmp_path / "ClickNick"
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)
    (ask,) = app.root.after_idle.call_args.args

    ask()

    showerror.assert_not_called()
    assert not home.exists()
    assert "when it has finished building" in session.pairing.error
    assert session.workspace_after_build == session.pairing.offer

    session.analysis.status = AnalysisStatus.READY
    app._workspace.place_after_build()

    showerror.assert_not_called()
    workspace = (home / "Conveyor").resolve()
    assert session.pairing.config == ProjectWorkspaceConfig("Conveyor", workspace)
    assert (workspace / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "generated\n"
    assert session.workspace_after_build is None


def test_a_failed_build_keeps_the_workspace_waiting(monkeypatch, tmp_path: Path) -> None:
    from clicknick.services.analysis_service import AnalysisStatus

    app, session = _building_app(monkeypatch, tmp_path)
    home = tmp_path / "ClickNick"
    (ask,) = app.root.after_idle.call_args.args
    ask()
    session.analysis.status = AnalysisStatus.FAILED
    session.analysis.project_is_current = False
    session.analysis.error = "The build failed."

    app._workspace.place_after_build()

    assert "Fix the build error" in session.pairing.error
    assert session.workspace_after_build is not None
    assert not home.exists()


def test_a_workspace_set_up_while_waiting_is_kept_after_the_build(
    monkeypatch, tmp_path: Path
) -> None:
    from clicknick.services.analysis_service import AnalysisStatus

    app, session = _building_app(monkeypatch, tmp_path)
    home = tmp_path / "ClickNick"
    (ask,) = app.root.after_idle.call_args.args
    ask()
    chosen = _config(tmp_path / "desk", "Conveyor")
    session.pairing = WorkspacePairing(chosen, [chosen])
    session.analysis.status = AnalysisStatus.READY

    app._workspace.place_after_build()

    assert session.pairing.config == chosen
    assert session.workspace_after_build is None
    assert not home.exists()


def test_setup_creates_plc_named_workspace_and_remembers_preference(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path / "Desktop", "IMHERE")
    save_config = MagicMock(return_value=config.sidecar_path)
    remember = MagicMock()
    monkeypatch.setattr(
        "clicknick.services.workspace_mirror.save_project_workspace_config", save_config
    )
    monkeypatch.setattr("clicknick.services.workspace_mirror.remember_project_sidecar", remember)

    app = _app(MagicMock(pairing=WorkspacePairing(), setup_window=None, pending_workspace=config))
    app._workspace._ensure_plc_name = MagicMock(return_value="IMHERE")
    app._workspace.source_dir = MagicMock(return_value=None)

    app._workspace._apply_setup()

    assert config.workspace_path.is_dir()
    save_config.assert_called_once_with(config)
    remember.assert_called_once_with(config.sidecar_path, preferred_for="IMHERE")
    app._session.use_workspace.assert_called_once_with(config)
    app._session.record_rung_stage.assert_called_once_with(0)
    app._start_analysis_build.assert_called_once_with()


def test_the_chosen_folder_is_the_workspace_with_nothing_appended(
    monkeypatch, tmp_path: Path
) -> None:
    folder = tmp_path / "workspaces" / "Packer"
    folder.mkdir(parents=True)
    monkeypatch.setattr(
        "clicknick.workspace_controller.filedialog.askdirectory",
        MagicMock(return_value=str(folder)),
    )

    askyesno = MagicMock(return_value=False)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askyesno", askyesno)
    app = _app(ConnectionSession(ClickConnection("1", 2, "LaserBall.ckp")))
    app._workspace_askyesno = askyesno
    app._workspace._ensure_plc_name = MagicMock(return_value="LaserBall")

    app._workspace._select_location()

    question = app._workspace_askyesno.call_args.args[1]
    assert question == f"Create the LaserBall workspace at {folder.resolve()}?"
    # No drops the choice.
    assert app._session.pending_workspace is None


def test_find_existing_workspace_selects_a_folder_not_a_config_file(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path, "LaserBall")
    save_project_workspace_config(config)
    monkeypatch.setattr(
        "clicknick.workspace_controller.filedialog.askdirectory",
        MagicMock(return_value=str(config.workspace_path)),
    )

    askyesno = MagicMock(return_value=False)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askyesno", askyesno)
    monkeypatch.setattr(
        "clicknick.workspace_controller.messagebox.askokcancel", MagicMock(return_value=False)
    )
    app = _app(ConnectionSession(ClickConnection("1", 2, "LaserBall.ckp")))
    app._workspace_askyesno = askyesno
    app._workspace._ensure_plc_name = MagicMock(return_value="LaserBall")

    app._workspace._select_existing()

    # Nothing was applied, so the choice leaves no trace in the pairing.
    app._workspace_askyesno.assert_not_called()
    assert app._session.pending_workspace is None
    assert app._session.pairing.matches == ()


def test_workspace_setup_prompts_for_and_writes_a_missing_plc_name(monkeypatch) -> None:
    ask_name = MagicMock(side_effect=["Bad.Name", "  Line 1  "])
    write_name = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.simpledialog.askstring", ask_name)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", MagicMock())
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showinfo", MagicMock())
    monkeypatch.setattr("pyclickplc.project.write_plc_name", write_name)
    monkeypatch.setattr(
        "clicknick.utils.click_temp.click_temp_dir", MagicMock(return_value=Path("CLICK-temp"))
    )

    app = _app(ConnectionSession(ClickConnection("1", 123, "Example.ckp"), has_database=True))
    app._workspace.plc_name = MagicMock(return_value=None)

    assert app._workspace._ensure_plc_name() == "Line 1"
    assert ask_name.call_count == 2
    write_name.assert_called_once_with(Path("CLICK-temp") / "Project.ini", "Line 1")
    app.plc_name_var.set.assert_called_once_with("Line 1")


def _setup_after_picking(monkeypatch, folder: Path, *, answer: bool = True):
    """Return (app, session, askyesno, askokcancel) with the folder picker set to *folder*."""
    askyesno = MagicMock(return_value=answer)
    askokcancel = MagicMock(return_value=True)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askyesno", askyesno)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askokcancel", askokcancel)
    monkeypatch.setattr(
        "clicknick.workspace_controller.filedialog.askdirectory",
        MagicMock(return_value=str(folder)),
    )
    session = ConnectionSession(ClickConnection("1", 2, "LaserBall.ckp"), has_database=True)
    session.setup_window = MagicMock()
    session.use_workspace = MagicMock()
    app = _app(session)
    app._workspace._ensure_plc_name = MagicMock(return_value="LaserBall")
    app._workspace.source_dir = MagicMock(return_value=None)
    return app, session, askyesno, askokcancel


def test_choosing_a_new_location_asks_to_create_the_workspace_and_yes_creates_it(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path, "LaserBall")
    config.workspace_path.mkdir()
    app, session, askyesno, askokcancel = _setup_after_picking(monkeypatch, config.workspace_path)

    app._workspace._select_location()

    assert (
        askyesno.call_args.args[1] == f"Create the LaserBall workspace at {config.workspace_path}?"
    )
    askokcancel.assert_not_called()
    loaded = load_project_workspace_config(config.sidecar_path)
    assert loaded.plc_name == "LaserBall"
    assert loaded.project_files == ("LaserBall.ckp",)
    session.use_workspace.assert_called_once_with(config)
    assert session.use_workspace.call_args.args[0].project_files == ("LaserBall.ckp",)


def test_answering_no_drops_the_chosen_location(monkeypatch, tmp_path: Path) -> None:
    config = _config(tmp_path, "LaserBall")
    config.workspace_path.mkdir()
    app, session, askyesno, _ = _setup_after_picking(
        monkeypatch, config.workspace_path, answer=False
    )

    app._workspace._select_location()

    askyesno.assert_called_once()
    assert session.pending_workspace is None
    assert not config.sidecar_path.exists()
    session.use_workspace.assert_not_called()


def test_finding_an_existing_workspace_asks_once_and_names_the_workspace(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path, "LaserBall")
    config.workspace_path.mkdir(parents=True)
    save_project_workspace_config(config)
    app, session, askyesno, askokcancel = _setup_after_picking(monkeypatch, config.workspace_path)

    app._workspace._select_existing()

    askyesno.assert_not_called()
    askokcancel.assert_called_once()
    assert askokcancel.call_args.args[1].startswith(
        f"Use the workspace at {config.workspace_path}?"
    )
    session.use_workspace.assert_called_once_with(config)


def test_choosing_the_paired_workspace_again_asks_nothing(monkeypatch, tmp_path: Path) -> None:
    config = _config(tmp_path, "LaserBall")
    config.workspace_path.mkdir(parents=True)
    save_project_workspace_config(config)
    app, session, askyesno, askokcancel = _setup_after_picking(monkeypatch, config.workspace_path)
    session.pairing = WorkspacePairing(config, [config])

    app._workspace._select_existing()

    askyesno.assert_not_called()
    askokcancel.assert_not_called()
    session.use_workspace.assert_not_called()


def test_choosing_a_paired_workspace_whose_folder_is_gone_offers_to_apply_it(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path, "LaserBall")
    # The user makes the folder again in the folder picker.
    config.workspace_path.mkdir()
    app, session, askyesno, _ = _setup_after_picking(monkeypatch, config.workspace_path)
    session.pairing = WorkspacePairing(config, [config])

    app._workspace._select_location()

    assert (
        askyesno.call_args.args[1] == f"Create the LaserBall workspace at {config.workspace_path}?"
    )
    session.use_workspace.assert_called_once_with(config)


def test_no_offer_is_made_when_the_earlier_saves_build_error_refuses_the_move(
    monkeypatch, tmp_path: Path
) -> None:
    app, session, askyesno, _ = _setup_after_picking(monkeypatch, tmp_path)
    app._workspace.source_dir = MagicMock(return_value=tmp_path / "temp-workspace")
    app._workspace.earlier_save_build_error = MagicMock(return_value="boom")
    shown = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", shown)

    app._workspace._select_location()

    askyesno.assert_not_called()
    shown.assert_called_once()
    session.use_workspace.assert_not_called()


def test_a_folder_with_files_and_no_workspace_is_refused_without_a_question(
    monkeypatch, tmp_path: Path
) -> None:
    folder = tmp_path / "Projects"
    folder.mkdir()
    (folder / "notes.txt").write_text("kept\n", encoding="utf-8")
    app, session, askyesno, askokcancel = _setup_after_picking(monkeypatch, folder)
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)

    app._workspace._select_location()

    askyesno.assert_not_called()
    askokcancel.assert_not_called()
    assert showerror.call_args.args[1].endswith("Pick an empty folder or make a new one.")
    assert session.pending_workspace is None
    session.use_workspace.assert_not_called()
    assert sorted(path.name for path in folder.iterdir()) == ["notes.txt"]


def test_create_workspace_refuses_a_folder_that_has_since_got_files(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path, "LaserBall")
    config.workspace_path.mkdir()
    app, session, _, askokcancel = _setup_after_picking(monkeypatch, config.workspace_path)
    session.pending_workspace = config
    (config.workspace_path / "notes.txt").write_text("kept\n", encoding="utf-8")
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)

    app._workspace._apply_setup()

    askokcancel.assert_not_called()
    assert "Pick an empty folder or make a new one." in showerror.call_args.args[1]
    assert not config.sidecar_path.exists()
    session.use_workspace.assert_not_called()


def test_a_folder_that_holds_a_workspace_gets_one_question_not_two(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path, "LaserBall")
    _write_workspace(config.workspace_path)
    save_project_workspace_config(config)
    app, session, askyesno, askokcancel = _setup_after_picking(monkeypatch, config.workspace_path)

    app._workspace._select_location()

    askyesno.assert_not_called()
    askokcancel.assert_called_once()
    assert "ClickNick will replace the files in src/plc" in askokcancel.call_args.args[1]
    session.use_workspace.assert_called_once()


def test_a_folder_that_holds_a_workspace_is_dropped_when_the_one_question_is_declined(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path, "LaserBall")
    _write_workspace(config.workspace_path)
    save_project_workspace_config(config)
    app, session, askyesno, askokcancel = _setup_after_picking(monkeypatch, config.workspace_path)
    askokcancel.return_value = False

    app._workspace._select_location()

    askyesno.assert_not_called()
    askokcancel.assert_called_once()
    assert session.pending_workspace is None
    session.use_workspace.assert_not_called()


def test_a_folder_whose_workspace_names_another_plc_is_refused(monkeypatch, tmp_path: Path) -> None:
    other = ProjectWorkspaceConfig("Laser Ball", tmp_path / "Laser-Ball")
    save_project_workspace_config(other)
    app, session, askyesno, askokcancel = _setup_after_picking(monkeypatch, other.workspace_path)
    app._workspace._ensure_plc_name = MagicMock(return_value="laser-ball")
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)

    app._workspace._select_location()

    askokcancel.assert_not_called()
    assert 'belongs to PLC "Laser Ball", not "laser-ball"' in showerror.call_args.args[1]
    session.use_workspace.assert_not_called()


def test_create_workspace_asks_where_new_workspaces_go_when_nobody_has_chosen(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path, "LaserBall")
    config.workspace_path.mkdir()
    app, session, _, _ = _setup_after_picking(monkeypatch, config.workspace_path)
    app.settings.workspace_home = None
    session.pending_workspace = config
    ask = MagicMock(return_value=WorkspaceHome())
    monkeypatch.setattr("clicknick.views.workspace_home_dialog.ask_workspace_home", ask)

    app._workspace._apply_setup()

    ask.assert_called_once()
    app.settings.set_workspace_home.assert_called_once_with(WorkspaceHome())
    session.use_workspace.assert_called_once_with(config)


def test_closing_the_question_at_create_workspace_creates_nothing(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path, "LaserBall")
    config.workspace_path.mkdir()
    app, session, _, _ = _setup_after_picking(monkeypatch, config.workspace_path)
    app.settings.workspace_home = None
    session.pending_workspace = config
    monkeypatch.setattr(
        "clicknick.views.workspace_home_dialog.ask_workspace_home", MagicMock(return_value=None)
    )

    app._workspace._apply_setup()

    app.settings.set_workspace_home.assert_not_called()
    assert not config.sidecar_path.exists()
    session.use_workspace.assert_not_called()


def test_using_an_existing_workspace_does_not_ask_where_new_workspaces_go(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path, "LaserBall")
    save_project_workspace_config(config)
    app, session, _, _ = _setup_after_picking(monkeypatch, config.workspace_path)
    app.settings.workspace_home = None
    session.pending_workspace = config
    ask = MagicMock()
    monkeypatch.setattr("clicknick.views.workspace_home_dialog.ask_workspace_home", ask)

    app._workspace._apply_setup()

    ask.assert_not_called()
    session.use_workspace.assert_called_once_with(config)


def test_picking_a_known_workspace_in_the_list_asks_to_use_it(monkeypatch, tmp_path: Path) -> None:
    config = _config(tmp_path, "LaserBall")
    config.workspace_path.mkdir()
    save_project_workspace_config(config)
    askyesno = MagicMock()
    askokcancel = MagicMock(return_value=True)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askyesno", askyesno)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askokcancel", askokcancel)
    session = ConnectionSession(ClickConnection("1", 2, "LaserBall.ckp"), has_database=True)
    session.setup_window = MagicMock()
    session.pairing = WorkspacePairing(None, [config])
    session.use_workspace = MagicMock()
    app = _app(session)
    app._workspace._ensure_plc_name = MagicMock(return_value="LaserBall")
    app._workspace.source_dir = MagicMock(return_value=None)

    app._workspace._on_config_selected(str(config.workspace_path))

    askyesno.assert_not_called()
    assert askokcancel.call_args.args[1].startswith(
        f"Use the workspace at {config.workspace_path}?"
    )
    session.use_workspace.assert_called_once()
    assert session.use_workspace.call_args.args[0].workspace_path == config.workspace_path


def test_closing_the_session_reports_a_choice_that_was_not_applied(tmp_path: Path) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "LaserBall.ckp"))
    session.setup_window = MagicMock()
    session.pending_workspace = _config(tmp_path, "LaserBall")
    app = _app(session)

    assert ConnectionController(app).close_session() is True
    assert app._session is None


def test_closing_the_session_reports_nothing_when_the_choice_is_the_paired_workspace(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path, "LaserBall")
    session = ConnectionSession(ClickConnection("1", 2, "LaserBall.ckp"))
    session.use_workspace(config)
    session.setup_window = MagicMock()
    session.pending_workspace = config
    app = _app(session)

    assert ConnectionController(app).close_session() is False


def test_closing_the_session_reports_nothing_when_no_setup_window_is_open() -> None:
    app = _app(ConnectionSession(ClickConnection("1", 2, "LaserBall.ckp")))

    assert ConnectionController(app).close_session() is False


def test_a_folder_chosen_after_the_click_window_showed_another_project_is_dropped(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "workspaces"
    home.mkdir()
    first = ConnectionSession(ClickConnection("1", 2, "LaserBall.ckp"))
    first.setup_window = MagicMock()
    other = ConnectionSession(ClickConnection("1", 2, "Other.ckp"))
    app = _app(first)
    app._workspace._ensure_plc_name = MagicMock(return_value="LaserBall")

    def choose_after_project_change(**_options):
        first.close()  # CLICK opened another project while the dialog was up.
        app._session = other
        return str(home)

    monkeypatch.setattr(
        "clicknick.workspace_controller.filedialog.askdirectory", choose_after_project_change
    )

    app._workspace._select_location()

    assert other.pending_workspace is None
    assert other.pairing.matches == ()


def test_a_plc_name_entered_after_the_click_window_closed_is_not_written(monkeypatch) -> None:
    write_name = MagicMock()
    monkeypatch.setattr("pyclickplc.project.write_plc_name", write_name)
    session = ConnectionSession(ClickConnection("1", 123, "Example.ckp"), has_database=True)
    app = _app(session)
    app._workspace.plc_name = MagicMock(return_value=None)

    def answer_after_close(*_args, **_options):
        session.close()  # CLICK's window closed while the prompt was up.
        app._session = None
        return "Line 1"

    monkeypatch.setattr("clicknick.workspace_controller.simpledialog.askstring", answer_after_close)

    assert app._workspace._ensure_plc_name() is None
    write_name.assert_not_called()


def test_setup_confirmed_after_the_click_window_closed_writes_nothing(
    monkeypatch, tmp_path: Path
) -> None:
    config = _config(tmp_path / "Desktop", "IMHERE")
    config.workspace_path.mkdir(parents=True)
    (config.workspace_path / "notes.txt").write_text("kept\n", encoding="utf-8")
    save_config = MagicMock(return_value=config.sidecar_path)
    remember = MagicMock()
    monkeypatch.setattr(
        "clicknick.services.workspace_mirror.save_project_workspace_config", save_config
    )
    monkeypatch.setattr("clicknick.services.workspace_mirror.remember_project_sidecar", remember)
    session = ConnectionSession(ClickConnection("1", 2, "IMHERE.ckp"), has_database=True)
    session.setup_window = MagicMock()
    session.pending_workspace = config
    session.use_workspace = MagicMock()
    app = _app(session)
    app._workspace._ensure_plc_name = MagicMock(return_value="IMHERE")
    app._workspace.source_dir = MagicMock(return_value=None)

    def confirm_after_close(*_args, **_options):
        session.close()  # CLICK's window closed while the question was up
        app._session = None
        return True

    monkeypatch.setattr(
        "clicknick.workspace_controller.messagebox.askokcancel", confirm_after_close
    )

    app._workspace._apply_setup()

    save_config.assert_not_called()
    remember.assert_not_called()
    session.use_workspace.assert_not_called()
    app._start_analysis_build.assert_not_called()


def test_open_workspace_uses_single_active_folder(tmp_path: Path) -> None:
    workspace = tmp_path / "LaserBall Workspace"
    controller = _app(None)._workspace
    controller.display_dir = MagicMock(return_value=workspace)
    controller._open_folder = MagicMock()

    controller.open_workspace()

    controller._open_folder.assert_called_once_with(
        workspace,
        title="Open Workspace",
        unavailable="Workspace is not available",
    )


# -- A file that ClickNick cannot read -----------------------------------------------------


def _line1_and_other(tmp_path: Path) -> tuple[ProjectWorkspaceConfig, ProjectWorkspaceConfig]:
    """Return (line1, other), the preferred workspaces of two PLCs.

    Both are outside the folder for all PLCs that the tests use.
    """
    line1 = ProjectWorkspaceConfig("Line1", (tmp_path / "elsewhere" / "Line1 Workspace").resolve())
    other = ProjectWorkspaceConfig("Other", (tmp_path / "elsewhere" / "Other").resolve())
    for config in (line1, other):
        config.workspace_path.mkdir(parents=True)
        remember_project_sidecar(
            save_project_workspace_config(config), preferred_for=config.plc_name
        )
    return line1, other


def _hold_open(monkeypatch, path: Path, reads: int | None = None) -> dict[str, int | None]:
    """Make reads of *path* fail as Windows fails them while another program holds it open.

    Fail the next *reads* reads, or every read if *reads* is None. Set ``"left"`` in the
    returned dict to 0 to let every later read through.
    """
    path = path.resolve()
    read_text = Path.read_text
    state: dict[str, int | None] = {"left": reads}

    def read(self: Path, *args, **kwargs):
        left = state["left"]
        if left != 0 and self.resolve() == path:
            if left is not None:
                state["left"] = left - 1
            raise PermissionError(
                13,
                "The process cannot access the file because it is being used by another process",
                str(self),
                32,
            )
        return read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    return state


@pytest.mark.parametrize("failed_reads", [1, 2, 3])
def test_a_locator_that_another_program_holds_open_offers_no_workspace(
    monkeypatch, tmp_path: Path, failed_reads: int
) -> None:
    line1, other = _line1_and_other(tmp_path)
    locator = _locator_path()
    text = locator.read_text(encoding="utf-8")
    home = tmp_path / "ClickNick"
    held = _hold_open(monkeypatch, locator, failed_reads)

    pairing = pair_workspace("Line1", "Line1.ckp", home)

    assert pairing.config is None and pairing.offer is None
    assert pairing.error.startswith(f"Could not read {locator.resolve()}: ")
    assert "If another program has the file open, close it." in pairing.error
    assert not home.exists()
    held["left"] = 0
    assert locator.read_text(encoding="utf-8") == text
    assert pair_workspace("Line1", "Line1.ckp", home).config == line1
    assert pair_workspace("Other", "Other.ckp", home).config == other
    assert not home.exists()


@pytest.mark.parametrize("home", [True, False], ids=["one folder", "a folder for each PLC"])
def test_an_empty_locator_offers_no_workspace_and_is_kept(tmp_path: Path, home: bool) -> None:
    line1, _other = _line1_and_other(tmp_path)
    locator = _locator_path()
    locator.write_text("", encoding="utf-8")
    folder = tmp_path / "ClickNick"

    pairing = pair_workspace("Line1", "Line1.ckp", folder if home else None)

    assert pairing.config is None and pairing.offer is None
    assert pairing.error.startswith(f"Could not read {locator.resolve()}: the file is empty.")
    assert "Repair or delete the file." in pairing.error
    assert not folder.exists()
    assert locator.read_text(encoding="utf-8") == ""
    # A choice that the user applies in Workspace setup does not write over it either.
    with pytest.raises(UnreadableFileError):
        remember_project_sidecar(line1.sidecar_path, preferred_for="Line1")
    assert locator.read_text(encoding="utf-8") == ""


def test_a_listed_sidecar_that_cannot_be_read_offers_no_workspace(
    monkeypatch, tmp_path: Path
) -> None:
    line1, _other = _line1_and_other(tmp_path)
    # An older ClickNick wrote the locator, so only the list records the workspace.
    locator = json.loads(_locator_path().read_text(encoding="utf-8"))
    locator.pop("plc_names")
    locator["preferred"] = {}
    _locator_path().write_text(json.dumps(locator), encoding="utf-8")
    home = tmp_path / "ClickNick"
    held = _hold_open(monkeypatch, line1.sidecar_path)

    pairing = pair_workspace("Line1", "Line1.ckp", home)

    assert pairing.config is None and pairing.offer is None
    assert pairing.error.startswith(f"Could not read {line1.sidecar_path}: ")
    assert not home.exists()
    held["left"] = 0
    assert pair_workspace("Line1", "Line1.ckp", home).config == line1


def test_a_sidecar_in_the_folder_for_all_plcs_that_cannot_be_read_is_left_alone(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    carried = ProjectWorkspaceConfig("Conveyor", (home / "Conveyor").resolve(), ("Conveyor.ckp",))
    _write_workspace(carried.workspace_path)
    save_project_workspace_config(carried)
    files = sorted(path.name for path in carried.workspace_path.iterdir())
    _hold_open(monkeypatch, carried.sidecar_path)

    pairing = pair_workspace("Conveyor", "Conveyor.ckp", home)

    assert pairing.config is None and pairing.offer is None
    assert pairing.error.startswith(f"Could not read {carried.sidecar_path}: ")
    assert sorted(path.name for path in carried.workspace_path.iterdir()) == files
    assert not _locator_path().exists()


def test_a_folder_for_all_plcs_that_cannot_be_listed_is_offered_no_workspace(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    (home / "Conveyor").mkdir(parents=True)
    scandir = os.scandir

    def refuse(path):
        if Path(path).name == "Conveyor":
            raise PermissionError(13, "Access is denied", str(path), 5)
        return scandir(path)

    with monkeypatch.context() as patch:
        patch.setattr("clicknick.services.workspace_mirror.os.scandir", refuse)
        pairing = pair_workspace("Conveyor", "Conveyor.ckp", home)

    assert pairing.config is None and pairing.offer is None
    assert f"ClickNick could not look in {home} for this PLC's folder: " in pairing.error
    assert list((home / "Conveyor").iterdir()) == []


class _UnreadableSettings:
    """Settings whose file another program holds open."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @property
    def workspace_home(self) -> WorkspaceHome | None:
        raise UnreadableFileError(self.path, "it is being used by another process", damaged=False)


def test_a_settings_file_that_cannot_be_read_asks_nothing_at_connect(
    monkeypatch, tmp_path: Path
) -> None:
    settings = tmp_path / "settings.json"
    monkeypatch.setattr(ConnectionSession, "plc_name", lambda _self: "Conveyor")
    app = _app(None)
    app.settings = _UnreadableSettings(settings)

    ConnectionController(app)._open_connection_session(ClickConnection("1", 2, "Conveyor.ckp"))

    pairing = app._session.pairing
    assert pairing.config is None and pairing.offer is None
    assert pairing.error.startswith(f"Could not read {settings}: ")
    app.root.after_idle.assert_not_called()
    assert not _locator_path().exists()


def test_a_settings_file_that_cannot_be_read_still_pairs_a_known_workspace(
    monkeypatch, tmp_path: Path
) -> None:
    line1, _other = _line1_and_other(tmp_path)
    monkeypatch.setattr(ConnectionSession, "plc_name", lambda _self: "Line1")
    app = _app(None)
    app.settings = _UnreadableSettings(tmp_path / "settings.json")

    ConnectionController(app)._open_connection_session(ClickConnection("1", 2, "Line1.ckp"))

    assert app._session.pairing.config == line1
    assert app._session.pairing.error is None


def test_opening_setup_with_an_unreadable_settings_file_asks_nothing_and_offers_nothing(
    monkeypatch, tmp_path: Path
) -> None:
    session = ConnectionSession(ClickConnection("1", 2, "Conveyor.ckp"))
    monkeypatch.setattr(session, "plc_name", lambda: "Conveyor")
    app = _app(session, None)
    settings = tmp_path / "settings.json"
    app.settings = _UnreadableSettings(settings)
    app._workspace._ensure_plc_name = MagicMock(return_value="Conveyor")
    ask = MagicMock()
    monkeypatch.setattr("clicknick.views.workspace_home_dialog.ask_workspace_home", ask)

    _open_setup(monkeypatch, app)

    ask.assert_not_called()
    assert session.pairing.config is None and session.pairing.offer is None
    assert session.pending_workspace is None
    assert session.pairing.error.startswith(f"Could not read {settings}: ")
    assert not _locator_path().exists()


def test_opening_setup_pairs_the_workspace_once_the_locator_can_be_read(
    monkeypatch, tmp_path: Path
) -> None:
    line1, _other = _line1_and_other(tmp_path)
    held = _hold_open(monkeypatch, _locator_path())
    session = ConnectionSession(ClickConnection("1", 2, "Line1.ckp"), has_database=True)
    monkeypatch.setattr(session, "plc_name", lambda: "Line1")
    session.load_workspace_pairing(tmp_path / "ClickNick")
    assert "close it" in session.pairing.error
    session.use_workspace = MagicMock()
    app = _app(session, WorkspaceHome(tmp_path / "ClickNick"))
    app._project_session = lambda: session
    app._workspace._ensure_plc_name = MagicMock(return_value="Line1")
    held["left"] = 0

    _open_setup(monkeypatch, app)

    session.use_workspace.assert_called_once_with(line1)
    assert not (tmp_path / "ClickNick").exists()


def test_workspace_setup_writes_no_sidecar_while_the_locator_cannot_be_read(
    monkeypatch, tmp_path: Path
) -> None:
    _line1_and_other(tmp_path)
    _locator_path().write_text("", encoding="utf-8")
    folder = tmp_path / "desk" / "Conveyor"
    folder.mkdir(parents=True)
    session = ConnectionSession(ClickConnection("1", 2, "Conveyor.ckp"))
    session.pending_workspace = ProjectWorkspaceConfig("Conveyor", folder.resolve())
    session.use_workspace = MagicMock()
    app = _app(session)
    app._project_session = lambda: session
    app._workspace._ensure_plc_name = MagicMock(return_value="Conveyor")
    app._workspace.source_dir = MagicMock(return_value=None)
    showerror = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.showerror", showerror)

    app._workspace._apply_setup()

    assert "the file is empty" in showerror.call_args.args[1]
    assert list(folder.iterdir()) == []
    assert _locator_path().read_text(encoding="utf-8") == ""
    session.use_workspace.assert_not_called()


def test_workspace_setup_keeps_a_sidecar_that_windows_cannot_look_up(
    monkeypatch, tmp_path: Path
) -> None:
    line1, other = _line1_and_other(tmp_path)
    stat = Path.stat

    def refuse(self: Path, *args, **kwargs):
        if self == line1.sidecar_path:
            raise PermissionError(13, "Access is denied", str(self), 5)
        return stat(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", refuse)
        remember_project_sidecar(other.sidecar_path, preferred_for="Other")

    sidecars = json.loads(_locator_path().read_text(encoding="utf-8"))["sidecars"]
    assert str(line1.sidecar_path) in sidecars


def test_the_locator_and_the_sidecars_reach_the_disk_before_they_replace_the_old_files(
    monkeypatch, tmp_path: Path
) -> None:
    synced = []
    fsync = os.fsync

    def record(descriptor: int) -> None:
        synced.append(descriptor)
        fsync(descriptor)

    monkeypatch.setattr("clicknick.services.workspace_mirror.os.fsync", record)

    remember_project_sidecar(save_project_workspace_config(_config(tmp_path, "Conveyor")))
    assert len(synced) == 2
    _made(tmp_path / "ClickNick", "Mixer", "Mixer.ckp")

    # The sidecar that create=True makes, and the locator again
    assert len(synced) == 4


# -- Pairing skips another PLC's sidecar that cannot be read -------------------------------


def _retire(tmp_path: Path) -> ProjectWorkspaceConfig:
    """Return the workspace of PLC Retired on a share, with a sidecar that a newer ClickNick wrote.

    The locator records it as Retired's workspace.
    """
    retired = ProjectWorkspaceConfig(
        "Retired", (tmp_path / "share" / "Retired Workspace").resolve()
    )
    retired.workspace_path.mkdir(parents=True)
    remember_project_sidecar(save_project_workspace_config(retired), preferred_for="Retired")
    retired.sidecar_path.write_text('version = 2\n[plc]\nname = "Retired"\n', encoding="utf-8")
    return retired


@pytest.mark.parametrize("home", [False, True], ids=["a folder for each PLC", "one folder"])
def test_another_plcs_sidecar_that_cannot_be_read_does_not_stop_the_pairing(
    tmp_path: Path, home: bool
) -> None:
    line1 = ProjectWorkspaceConfig("Line1", (tmp_path / "local" / "Line1 Workspace").resolve())
    line1.workspace_path.mkdir(parents=True)
    remember_project_sidecar(save_project_workspace_config(line1), preferred_for="Line1")
    retired = _retire(tmp_path)
    text = retired.sidecar_path.read_text(encoding="utf-8")
    folder = tmp_path / "ClickNick"

    pairing = pair_workspace("Line1", "line1.ckp", folder if home else None)

    assert pairing.config == line1
    assert pairing.error is None and pairing.offer is None
    assert not folder.exists()
    assert retired.sidecar_path.read_text(encoding="utf-8") == text
    assert (
        str(retired.sidecar_path)
        in json.loads(_locator_path().read_text(encoding="utf-8"))["sidecars"]
    )


def test_another_plcs_sidecar_that_cannot_be_read_does_not_stop_the_offer(tmp_path: Path) -> None:
    _retire(tmp_path)
    home = tmp_path / "ClickNick"

    pairing = pair_workspace("Conveyor", "Conveyor.ckp", home)

    assert pairing.offer == ProjectWorkspaceConfig("Conveyor", (home / "Conveyor").resolve())
    assert pairing.error is None


def test_a_sidecar_that_cannot_be_read_and_names_no_plc_in_the_locator_stops_the_offer(
    tmp_path: Path,
) -> None:
    retired = _retire(tmp_path)
    locator = json.loads(_locator_path().read_text(encoding="utf-8"))
    locator.pop("plc_names")
    locator["preferred"] = {}
    _locator_path().write_text(json.dumps(locator), encoding="utf-8")
    home = tmp_path / "ClickNick"

    pairing = pair_workspace("Conveyor", "Conveyor.ckp", home)

    assert pairing.offer is None
    assert pairing.error.startswith(f"Could not read {retired.sidecar_path}: ")
    assert 'tell whether PLC "Conveyor" has a workspace' in pairing.error
    assert not home.exists()


def _locator_held_open(monkeypatch, tmp_path: Path) -> None:
    _line1_and_other(tmp_path)
    _hold_open(monkeypatch, _locator_path())


def _locator_empty(monkeypatch, tmp_path: Path) -> None:
    _line1_and_other(tmp_path)
    _locator_path().write_text("", encoding="utf-8")


def _unnamed_sidecar_held_open(monkeypatch, tmp_path: Path) -> None:
    # The locator lists the sidecar and records no PLC that it belongs to.
    line1, _other = _line1_and_other(tmp_path)
    locator = json.loads(_locator_path().read_text(encoding="utf-8"))
    locator.pop("plc_names")
    locator["preferred"].pop("line1")
    _locator_path().write_text(json.dumps(locator), encoding="utf-8")
    _hold_open(monkeypatch, line1.sidecar_path)


def _own_workspace_missing(monkeypatch, tmp_path: Path) -> None:
    config = ProjectWorkspaceConfig("Conveyor", (tmp_path / "stick" / "Conveyor").resolve())
    config.workspace_path.mkdir(parents=True)
    remember_project_sidecar(save_project_workspace_config(config), preferred_for="Conveyor")
    shutil.rmtree(tmp_path / "stick")


def _home_sidecar_held_open(monkeypatch, tmp_path: Path) -> None:
    folder = tmp_path / "ClickNick" / "Conveyor"
    save_project_workspace_config(ProjectWorkspaceConfig("Conveyor", folder.resolve()))
    _hold_open(monkeypatch, folder / ".clicknick.toml")


def _home_folder_unlisted(monkeypatch, tmp_path: Path) -> None:
    (tmp_path / "ClickNick" / "Conveyor").mkdir(parents=True)
    scandir = os.scandir

    def refuse(path):
        if Path(path).name == "Conveyor":
            raise PermissionError(13, "Access is denied", str(path), 5)
        return scandir(path)

    monkeypatch.setattr("clicknick.services.workspace_mirror.os.scandir", refuse)


@pytest.mark.parametrize(
    "unreadable",
    [
        _locator_held_open,
        _locator_empty,
        _unnamed_sidecar_held_open,
        _own_workspace_missing,
        _home_sidecar_held_open,
        _home_folder_unlisted,
    ],
)
def test_connect_asks_nothing_while_clicknick_cannot_tell_that_the_plc_has_no_workspace(
    monkeypatch, tmp_path: Path, unreadable
) -> None:
    unreadable(monkeypatch, tmp_path)
    home = tmp_path / "ClickNick"
    before = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))

    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home))

    pairing = app._session.pairing
    assert pairing.config is None and pairing.offer is None
    assert pairing.error
    app.root.after_idle.assert_not_called()
    askyesno.assert_not_called()
    assert sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*")) == before


# -- Asking to add the PLC when the user chooses where workspaces go -------------


def _chosen_in_setup(monkeypatch, tmp_path: Path, home: WorkspaceHome, plc_name: str | None):
    """Return (app, session, askyesno): a connected project with Workspace setup open.

    *home* is the answer saved before. Every yes/no question is answered No.
    """
    session = ConnectionSession(ClickConnection("1", 2, "Conveyor.ckp"), has_database=True)
    monkeypatch.setattr(session, "plc_name", lambda: plc_name)
    session.setup_window = MagicMock()
    app = _app(session, home)
    app._workspace.source_dir = MagicMock(return_value=None)
    askyesno = MagicMock(return_value=False)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askyesno", askyesno)
    monkeypatch.setattr(
        "clicknick.services.workspace_mirror.default_workspace_home",
        lambda: tmp_path / "Documents" / "ClickNick",
    )
    return app, session, askyesno


def test_choosing_one_folder_in_setup_asks_at_once_to_add_the_plc(
    monkeypatch, tmp_path: Path
) -> None:
    app, session, askyesno = _chosen_in_setup(monkeypatch, tmp_path, WorkspaceHome(), "Conveyor")
    askyesno.return_value = True
    home = tmp_path / "Documents" / "ClickNick"

    app._workspace.choose_home("one")

    app.settings.set_workspace_home.assert_called_once_with(WorkspaceHome(home))
    askyesno.assert_called_once()
    assert askyesno.call_args.args[1].startswith('Add PLC "Conveyor" to your workspace folder?')
    assert askyesno.call_args.kwargs["parent"] is session.setup_window
    workspace = (home / "Conveyor").resolve()
    assert session.pairing.config == ProjectWorkspaceConfig("Conveyor", workspace)
    assert (workspace / ".clicknick.toml").is_file()


def test_changing_the_folder_for_all_plcs_asks_to_add_the_plc_there(
    monkeypatch, tmp_path: Path
) -> None:
    old = tmp_path / "Old"
    new = tmp_path / "New"
    app, session, askyesno = _chosen_in_setup(monkeypatch, tmp_path, WorkspaceHome(old), "Conveyor")
    session.load_workspace_pairing(old)
    assert session.pairing.offer.workspace_path == (old / "Conveyor").resolve()
    monkeypatch.setattr(
        "clicknick.workspace_controller.filedialog.askdirectory",
        MagicMock(return_value=str(new)),
    )

    app._workspace.change_home_folder()

    app.settings.set_workspace_home.assert_called_once_with(WorkspaceHome(new))
    offer = ProjectWorkspaceConfig("Conveyor", (new / "Conveyor").resolve())
    assert session.pairing.offer == offer
    assert str(offer.workspace_path) in askyesno.call_args.args[1]
    # No makes nothing, and Workspace setup still offers the folder.
    assert not new.exists()
    assert app._workspace._setup_view_state(session).add_button == "Add to New folder"


def test_choosing_a_folder_for_each_plc_asks_nothing(monkeypatch, tmp_path: Path) -> None:
    home = tmp_path / "ClickNick"
    app, session, askyesno = _chosen_in_setup(
        monkeypatch, tmp_path, WorkspaceHome(home), "Conveyor"
    )

    app._workspace.choose_home("each")

    app.settings.set_workspace_home.assert_called_once_with(WorkspaceHome())
    askyesno.assert_not_called()
    assert session.pairing.offer is None
    assert app._workspace._setup_view_state(session).add_button is None


def test_choosing_the_saved_answer_again_saves_nothing_and_asks_nothing(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    app, _session, askyesno = _chosen_in_setup(
        monkeypatch, tmp_path, WorkspaceHome(home), "Conveyor"
    )

    app._workspace.choose_home("one")

    app.settings.set_workspace_home.assert_not_called()
    askyesno.assert_not_called()


# -- Asking for a missing PLC name in the same question ---------------------------


@pytest.fixture
def name_question(monkeypatch, tmp_path: Path):
    """Replace the question that names the PLC with one that types the names in *answers*.

    Set ``answers`` to the names to type, in order, and ``say_yes`` to False to answer No.
    The fixture records the messages that the question showed in ``refused`` and its
    parent in ``parents``. Project.ini is in a temporary folder.
    """
    state = MagicMock(answers=["CasePacker"], say_yes=True, refused=[], parents=[])

    def ask(parent, _home, accept):
        state.parents.append(parent)
        if not state.say_yes:
            return None
        for name in state.answers:
            message = accept(name.strip())
            if message is None:
                return name.strip()
            state.refused.append(message)
        return None

    ini = tmp_path / "CLICK-temp" / "Project.ini"
    monkeypatch.setattr(ConnectionSession, "project_ini", property(lambda _self: ini))
    state.write = MagicMock()
    monkeypatch.setattr("pyclickplc.project.write_plc_name", state.write)
    state.read = MagicMock(return_value=None)
    monkeypatch.setattr("pyclickplc.project.read_plc_name", state.read)
    monkeypatch.setattr("clicknick.views.add_plc_dialog.ask_to_name_and_add", ask)
    state.ini = ini
    return state


def test_connect_without_a_plc_name_asks_for_the_name_and_adds_the_plc_in_one_question(
    monkeypatch, tmp_path: Path, name_question
) -> None:
    home = tmp_path / "ClickNick"
    name_question.answers = ["Bad.Name", "CON", "CasePacker"]
    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home), plc_name=None)
    session = app._session
    assert session.pairing.offer_home == home
    app._project_session = lambda: session
    (ask,) = app.root.after_idle.call_args.args

    ask()

    assert len(name_question.refused) == 2
    assert 'Windows keeps the name "CON"' in name_question.refused[1]
    # One question asks for both. No second question follows.
    askyesno.assert_not_called()
    name_question.write.assert_called_once_with(name_question.ini, "CasePacker")
    app.plc_name_var.set.assert_called_once_with("CasePacker")
    workspace = (home / "CasePacker").resolve()
    assert session.pairing.config == ProjectWorkspaceConfig("CasePacker", workspace)
    assert (workspace / ".clicknick.toml").is_file()


def test_the_name_question_never_writes_over_a_name_that_project_ini_holds(
    monkeypatch, tmp_path: Path, name_question
) -> None:
    # At connect, Project.ini could not be read. By the time of Yes, it reads a name.
    home = tmp_path / "ClickNick"
    name_question.read.return_value = "Conveyor"
    app, _askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home), plc_name=None)
    (ask,) = app.root.after_idle.call_args.args

    ask()

    assert name_question.refused == [
        'This project has the PLC name "Conveyor" already. Choose No, then open Workspace '
        "setup to add the PLC."
    ]
    name_question.write.assert_not_called()
    assert not home.exists()


def test_no_to_the_name_question_writes_nothing(monkeypatch, tmp_path: Path, name_question) -> None:
    home = tmp_path / "ClickNick"
    name_question.say_yes = False
    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home), plc_name=None)
    (ask,) = app.root.after_idle.call_args.args

    ask()

    askyesno.assert_not_called()
    name_question.write.assert_not_called()
    assert app._session.pairing.config is None
    assert not home.exists()


def test_a_project_with_no_plc_name_asks_nothing_with_a_folder_for_each_plc(
    monkeypatch, tmp_path: Path, name_question
) -> None:
    app, _askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(), plc_name=None)

    assert app._session.pairing == WorkspacePairing()
    app.root.after_idle.assert_not_called()


def test_choosing_one_folder_for_a_project_with_no_plc_name_asks_for_the_name(
    monkeypatch, tmp_path: Path, name_question
) -> None:
    app, session, askyesno = _chosen_in_setup(monkeypatch, tmp_path, WorkspaceHome(), None)
    home = tmp_path / "Documents" / "ClickNick"

    app._workspace.choose_home("one")

    askyesno.assert_not_called()
    assert name_question.parents == [session.setup_window]
    name_question.write.assert_called_once_with(name_question.ini, "CasePacker")
    assert session.pairing.config.workspace_path == (home / "CasePacker").resolve()


def test_the_setup_add_button_asks_for_the_name_as_the_connect_does(
    monkeypatch, tmp_path: Path, name_question
) -> None:
    home = tmp_path / "ClickNick"
    app, session, askyesno = _chosen_in_setup(monkeypatch, tmp_path, WorkspaceHome(home), None)
    session.load_workspace_pairing(home)
    view = app._workspace._setup_view_state(session)
    assert view.add_button == "Add to ClickNick folder"
    assert str(home) in view.add_detail

    app._workspace._add_from_setup()

    askyesno.assert_not_called()
    assert name_question.parents == [session.setup_window]
    assert session.pairing.config.workspace_path == (home / "CasePacker").resolve()


def test_the_setup_add_button_makes_the_offered_workspace_without_a_question(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    app, session, askyesno = _chosen_in_setup(
        monkeypatch, tmp_path, WorkspaceHome(home), "Conveyor"
    )
    session.load_workspace_pairing(home)

    app._workspace._add_from_setup()

    askyesno.assert_not_called()
    workspace = (home / "Conveyor").resolve()
    assert session.pairing.config == ProjectWorkspaceConfig("Conveyor", workspace)
    assert app._workspace._setup_view_state(session).add_button is None


# -- Asking at every connect -------------------------------------------------------


def test_connecting_again_to_the_same_window_and_project_asks_again(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home), answer=False)
    app.root.after_idle.call_args.args[0]()
    controller = ConnectionController(app)
    controller.close_session()

    controller._open_connection_session(ClickConnection("1", 2, "Conveyor.ckp"))

    assert app.root.after_idle.call_count == 2
    app.root.after_idle.call_args.args[0]()
    assert askyesno.call_count == 2


def test_the_connect_after_a_new_folder_for_all_plcs_offers_the_new_folder(
    monkeypatch, tmp_path: Path
) -> None:
    app, _askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(tmp_path / "Old"), answer=False)
    controller = ConnectionController(app)
    controller.close_session()
    app.settings.workspace_home = WorkspaceHome(tmp_path / "New")

    controller._open_connection_session(ClickConnection("1", 2, "Conveyor.ckp"))

    offer = app._session.pairing.offer
    assert offer.workspace_path == (tmp_path / "New" / "Conveyor").resolve()
    assert app.root.after_idle.call_count == 2


def test_a_plc_with_an_older_workspace_folder_is_paired_without_a_question(
    monkeypatch, tmp_path: Path
) -> None:
    config = ProjectWorkspaceConfig("Conveyor", (tmp_path / "Conveyor Workspace").resolve())
    config.workspace_path.mkdir()
    remember_project_sidecar(save_project_workspace_config(config), preferred_for="Conveyor")
    home = tmp_path / "ClickNick"

    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home))

    assert app._session.pairing.config == config
    app.root.after_idle.assert_not_called()
    askyesno.assert_not_called()
    assert not home.exists()
    assert app._workspace._setup_view_state(app._session).workspace == config.workspace_path


# -- A choice that the user does not apply leaves no trace ---------------------------


def test_a_folder_declined_in_setup_leaves_the_pairing_as_it_was(
    monkeypatch, tmp_path: Path
) -> None:
    app, session, askyesno = _chosen_in_setup(monkeypatch, tmp_path, WorkspaceHome(), "Conveyor")
    session.load_workspace_pairing(None)
    before = session.pairing
    picked = tmp_path / "Picked"
    picked.mkdir()
    monkeypatch.setattr(
        "clicknick.workspace_controller.filedialog.askdirectory",
        MagicMock(return_value=str(picked)),
    )
    app._workspace._ensure_plc_name = MagicMock(return_value="Conveyor")

    app._workspace._select_location()

    askyesno.assert_called_once()
    assert session.pairing is before
    assert session.pending_workspace is None
    assert app._workspace._setup_view_state(session).known == ()
    # A later choice of one folder pairs the project again and asks to add the PLC.
    askyesno.reset_mock()
    app._workspace.choose_home("one")

    askyesno.assert_called_once()
    offer = session.pairing.offer
    assert offer.workspace_path == (tmp_path / "Documents" / "ClickNick" / "Conveyor").resolve()


def test_a_workspace_found_and_declined_in_setup_stops_the_add_question(
    monkeypatch, tmp_path: Path
) -> None:
    app, session, askyesno = _chosen_in_setup(monkeypatch, tmp_path, WorkspaceHome(), "Conveyor")
    session.load_workspace_pairing(None)
    before = session.pairing
    found = _config(tmp_path / "Elsewhere", "Conveyor")
    save_project_workspace_config(found)
    monkeypatch.setattr(
        "clicknick.workspace_controller.filedialog.askdirectory",
        MagicMock(return_value=str(found.workspace_path)),
    )
    askokcancel = MagicMock(return_value=False)
    monkeypatch.setattr("clicknick.workspace_controller.messagebox.askokcancel", askokcancel)
    app._workspace._ensure_plc_name = MagicMock(return_value="Conveyor")

    app._workspace._select_existing()

    askokcancel.assert_called_once()
    # The user declined the workspace, so the pairing is as it was.
    assert session.pairing is before
    assert session.found_workspace == found
    # ClickNick has just shown a workspace for this PLC, so it offers to make no other one
    # for the rest of the connection.
    app._workspace.choose_home("one")
    app._workspace.ask_to_add_workspace(session)
    app._workspace._add_from_setup()

    assert session.pairing.offer is not None
    askyesno.assert_not_called()
    assert session.pairing.config is None
    assert not session.pairing.offer.workspace_path.exists()
    assert app._workspace._setup_view_state(session).add_button is None


def test_a_yes_that_waits_for_a_build_is_not_asked_again_when_the_choice_changes(
    monkeypatch, tmp_path: Path
) -> None:
    home = tmp_path / "ClickNick"
    app, session, askyesno = _chosen_in_setup(
        monkeypatch, tmp_path, WorkspaceHome(home), "Conveyor"
    )
    session.load_workspace_pairing(home)
    offer = session.pairing.offer
    monkeypatch.setattr(WorkspaceController, "_building", staticmethod(lambda _session: True))
    app._workspace._add_workspace(session, offer)
    assert session.workspace_after_build == offer
    monkeypatch.setattr(
        "clicknick.workspace_controller.filedialog.askdirectory",
        MagicMock(return_value=str(tmp_path / "Other")),
    )

    app._workspace.choose_home("each")
    app.settings.workspace_home = WorkspaceHome()
    app._workspace.change_home_folder()

    askyesno.assert_not_called()
    # The user said Yes to that folder, so ClickNick still makes it there after the build.
    assert session.workspace_after_build == offer
    assert app._workspace._setup_view_state(session).add_button is None


def test_a_project_ini_that_cannot_be_read_offers_no_name_question(
    monkeypatch, tmp_path: Path
) -> None:
    ini = tmp_path / "CLICK-temp" / "Project.ini"
    monkeypatch.setattr(ConnectionSession, "project_ini", property(lambda _self: ini))
    home = tmp_path / "ClickNick"

    app, askyesno = _connect(monkeypatch, tmp_path, WorkspaceHome(home), plc_name=None)

    pairing = app._session.pairing
    assert pairing.offer_home is None and pairing.offer is None
    assert pairing.error.startswith("Could not read the PLC name from Project.ini: ")
    app.root.after_idle.assert_not_called()
    askyesno.assert_not_called()


def test_the_setup_buttons_wait_for_a_box_that_the_dialog_queue_shows(
    monkeypatch, tmp_path: Path
) -> None:
    app, _session, _askyesno = _chosen_in_setup(monkeypatch, tmp_path, WorkspaceHome(), "Conveyor")
    order: list[str] = []
    app._workspace.choose_home = MagicMock(side_effect=lambda choice: order.append(choice))
    window_class = MagicMock()
    monkeypatch.setattr("clicknick.views.workspace_setup_window.WorkspaceSetupWindow", window_class)
    app._workspace._setup_view = None
    app._session.setup_window = None
    app._workspace.open_setup_window()
    actions = window_class.call_args.args[1]

    def build_warning() -> None:
        # The user clicks a radio button while the box is open.
        actions.choose_home("one")
        order.append("box closed")

    app._dialogs.show(build_warning)

    assert order == ["box closed", "one"]
