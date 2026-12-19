"""Main-window information architecture and status wiring."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

from clicknick.app import APP_POST_PUMP_MS, ClickNickApp
from clicknick.connection_session import ClickConnection, ConnectionSession
from clicknick.services.workspace_mirror import (
    ProjectWorkspaceConfig,
    WorkspaceDirectoryInfo,
    WorkspacePairing,
)
from clicknick.services.workspace_service import WorkspaceState, WorkspaceStatus
from clicknick.utils.dialog_queue import DialogQueue
from clicknick.utils.scheduling import UiInbox
from clicknick.workspace_controller import WorkspaceController


@pytest.mark.parametrize(
    ("index", "mode"),
    [
        (0, "none"),
        (1, "prefix"),
        (2, "contains"),
        (3, "containsplus"),
    ],
)
def test_match_mode_slider_preserves_filter_modes(index: int, mode: str) -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app.match_mode_index_var = MagicMock()
    app.settings = SimpleNamespace(search_var=MagicMock())

    app._on_match_mode_changed(str(index))

    app.match_mode_index_var.set.assert_called_once_with(float(index))
    app.settings.search_var.set.assert_called_once_with(mode)


def test_autocomplete_options_menu_uses_existing_setting_variables() -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app.settings = SimpleNamespace(
        sort_by_nickname_var=object(),
        show_info_tooltip_var=object(),
        exclude_sc_sd_var=object(),
    )
    app._on_sort_option_changed = MagicMock()
    menu = MagicMock()

    app._populate_autocomplete_options_menu(menu)

    assert menu.add_checkbutton.call_args_list == [
        call(
            label="Sort A→Z",
            variable=app.settings.sort_by_nickname_var,
            command=app._on_sort_option_changed,
        ),
        call(
            label="Show Tooltips",
            variable=app.settings.show_info_tooltip_var,
        ),
        call(
            label="Exclude SC/SD Addresses",
            variable=app.settings.exclude_sc_sd_var,
        ),
    ]


def test_workspace_options_menu_exposes_active_folder_and_setup() -> None:
    workspace = WorkspaceController(SimpleNamespace(_session=None))
    workspace.display_dir = MagicMock(return_value=None)
    workspace.open_workspace = MagicMock()
    workspace.open_setup_window = MagicMock()
    menu = MagicMock()
    menu.index.return_value = 0

    workspace.populate_options_menu(menu)

    assert menu.mock_calls == [
        call.add_command(
            label="Open Temporary Workspace",
            command=workspace.open_workspace,
            state="disabled",
        ),
        call.index("end"),
        call.add_separator(),
        call.add_command(
            label="View/Setup Workspace...",
            command=workspace.open_setup_window,
        ),
        call.add_command(
            label="Restore Edits from Backup...",
            command=workspace.restore_edits,
        ),
    ]


def test_open_workspace_menu_items_follow_active_directory(tmp_path) -> None:
    app = SimpleNamespace(_session=None)
    workspace = WorkspaceController(app)
    workspace.display_dir = MagicMock(return_value=None)
    options_menu, workspace_menu = MagicMock(), MagicMock()
    options_menu.index.return_value = 0
    workspace_menu.index.return_value = 3
    workspace.add_open_entry(options_menu)
    workspace.add_open_entry(workspace_menu)
    options_menu.reset_mock()
    workspace_menu.reset_mock()

    workspace.refresh_menu_states()

    options_menu.entryconfigure.assert_called_once_with(
        0, label="Open Temporary Workspace", state="disabled"
    )
    workspace_menu.entryconfigure.assert_called_once_with(
        3, label="Open Temporary Workspace", state="disabled"
    )

    options_menu.reset_mock()
    workspace_menu.reset_mock()
    workspace.display_dir.return_value = tmp_path

    workspace.refresh_menu_states()

    options_menu.entryconfigure.assert_called_once_with(
        0, label="Open Temporary Workspace", state="normal"
    )
    workspace_menu.entryconfigure.assert_called_once_with(
        3, label="Open Temporary Workspace", state="normal"
    )

    options_menu.reset_mock()
    workspace_menu.reset_mock()
    app._session = SimpleNamespace(pairing=WorkspacePairing(object()))

    workspace.refresh_menu_states()

    options_menu.entryconfigure.assert_called_once_with(0, label="Open Workspace", state="normal")
    workspace_menu.entryconfigure.assert_called_once_with(3, label="Open Workspace", state="normal")


def test_main_window_is_revealed_once_at_its_settled_requested_size() -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app.root = MagicMock()
    app.root.winfo_reqwidth.return_value = 760
    app.root.winfo_reqheight.return_value = 450
    app._main_window_shown = False

    app._show_main_window()
    app._show_main_window()

    app.root.update_idletasks.assert_called_once_with()
    app.root.geometry.assert_called_once_with("760x450")
    app.root.deiconify.assert_called_once_with()
    assert app._main_window_shown is True


def test_run_finishes_initial_refresh_before_revealing_main_window() -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app.root = MagicMock()
    app._connection = MagicMock()
    app._show_main_window = MagicMock()
    lifecycle = MagicMock()
    lifecycle.attach_mock(app._connection.refresh_click_instances, "refresh")
    lifecycle.attach_mock(app._show_main_window, "show")
    lifecycle.attach_mock(app.root.mainloop, "mainloop")

    app.run()

    assert lifecycle.mock_calls == [call.refresh(), call.show(), call.mainloop()]


def test_ui_refresh_sets_title_and_workspace_details(tmp_path: Path) -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    variable_names = (
        "workspace_status_var",
        "workspace_detail_var",
        "workspace_group_title_var",
        "project_name_var",
        "mirror_status_var",
        "mirror_detail_var",
        "mirror_path_var",
        "workspace_folder_var",
        "plc_name_var",
        "generated_dir_var",
        "workspace_config_path_var",
        "last_regenerated_var",
        "last_backup_var",
        "test_group_title_var",
        "simulation_action_var",
    )
    for name in variable_names:
        setattr(app, name, MagicMock())
    app._workspace_refresh_after_id = None
    workspace = app._workspace = WorkspaceController(app)
    workspace.status = MagicMock(return_value=WorkspaceStatus(WorkspaceState.CLEAN, "Clean"))
    mirror = tmp_path / "IMHERE Workspace"
    project = tmp_path / "Example.ckp"
    workspace.display_dir = MagicMock(return_value=mirror)
    workspace.directory_info = MagicMock(
        return_value=WorkspaceDirectoryInfo(
            generated_dir=tmp_path / "pyrung_project",
            config_path=project,
            mirror_dir=mirror,
            last_regenerated_at=None,
            last_backup_at=None,
        )
    )
    workspace.plc_name = MagicMock(return_value="IMHERE")
    app.repairs_menu = MagicMock()
    app._repairs_system_nicknames_index = 0
    app._session = SimpleNamespace(
        click=ClickConnection("1", 2, "Example.ckp"),
        pairing=WorkspacePairing(ProjectWorkspaceConfig("IMHERE", mirror)),
        analysis=SimpleNamespace(system_nickname_repairs=(object(),)),
        synced_pending=2,
        simulation=None,
        has_database=True,
    )
    app._data = None
    app.root = MagicMock()
    review_button = MagicMock()
    workspace.add_review_button(review_button)

    app._refresh_ui()

    # A clean workspace without a backup has nothing to review.
    review_button.configure.assert_called_once_with(state="disabled")
    app.root.title.assert_called_once_with(
        "ClickNick - Example.ckp (2 tags synced - Save in CLICK)"
    )

    app.workspace_status_var.set.assert_called_once_with("Clean")
    app.workspace_group_title_var.set.assert_called_once_with("Workspace - Clean")
    app.project_name_var.set.assert_called_once_with("Example.ckp")
    app.mirror_status_var.set.assert_called_once_with("Durable")
    app.mirror_path_var.set.assert_called_once_with(str(mirror))
    # The Workspace group names the folder that the project uses.
    app.workspace_folder_var.set.assert_called_once_with(f"Folder: {mirror}")
    app.plc_name_var.set.assert_called_once_with("IMHERE")
    app.test_group_title_var.set.assert_called_once_with("Test - Sim off")
    app.workspace_config_path_var.set.assert_called_once_with(str(project))
    app.repairs_menu.entryconfigure.assert_called_once_with(0, state="normal")
    app.workspace_detail_var.set.assert_called_once_with("")

    # A failed build shows its reason under the workspace status
    workspace.status.return_value = WorkspaceStatus(
        WorkspaceState.FAILED, "Could not build the workspace", detail="TypeError: bad rung"
    )
    app._refresh_ui()

    app.workspace_detail_var.set.assert_called_with("TypeError: bad rung")
    app.workspace_group_title_var.set.assert_called_with(
        "Workspace - Could not build the workspace"
    )


def test_changing_shown_state_schedules_one_idle_refresh() -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app.root = MagicMock()
    app._ui_refresh_id = None
    app._refresh_ui = MagicMock()

    app._session = ConnectionSession(ClickConnection("1", 2, "Example.ckp"))
    app._data = None

    app.root.after_idle.assert_called_once()
    app._refresh_ui.assert_not_called()
    app.root.after_idle.call_args.args[0]()
    app._refresh_ui.assert_called_once_with()
    assert app._ui_refresh_id is None
    assert app._click == ClickConnection("1", 2, "Example.ckp")

    app._session = None
    assert app.root.after_idle.call_count == 2


def test_simulation_toggle_reports_and_switches_state() -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app._session = None
    assert app._simulation_summary() == ("Test - Sim off", "Start")

    simulation = SimpleNamespace(
        enabled=True, summary_text="on :502", turn_off=MagicMock(), turn_on=MagicMock()
    )
    app._session = SimpleNamespace(simulation=simulation)
    assert app._simulation_summary() == ("Test - Sim on :502", "Stop")

    app._toggle_simulation()
    simulation.turn_off.assert_called_once_with()

    simulation.enabled = False
    app._simulation_for_window = MagicMock(return_value=simulation)
    app._toggle_simulation()
    simulation.turn_on.assert_called_once_with()


@pytest.mark.parametrize("answer", [True, False])
def test_new_legacy_encodings_pop_up_and_offer_review_changes(monkeypatch, answer: bool) -> None:
    from clicknick.ladder.program import LegacyEncoding

    app = ClickNickApp.__new__(ClickNickApp)
    app.root = MagicMock()
    app._ui_refresh_id = None
    app._refresh_ui = MagicMock()
    app._workspace = MagicMock()
    detail = "it is stored as 16-bit and CLICK runs it as 4464."
    found = (LegacyEncoding("main.csv", "Main Program", 12, "Math", "H70000", detail),)
    app._session = SimpleNamespace(legacy_encodings_to_report=MagicMock(return_value=found))
    app._dialogs = DialogQueue()
    ask = MagicMock(return_value=answer)
    monkeypatch.setattr("clicknick.app.messagebox.askyesno", ask)

    app._report_legacy_encodings()

    message = ask.call_args.args[1]
    assert f"Main Program rung 12, Math H70000: {detail}" in message
    assert "Open Review Changes now?" in message
    assert app._workspace.review_changes.called is answer

    # The next build finds nothing new, so it shows no popup.
    ask.reset_mock()
    app._session.legacy_encodings_to_report.return_value = ()
    app._report_legacy_encodings()
    ask.assert_not_called()


def _popup_app(found):
    app = ClickNickApp.__new__(ClickNickApp)
    app.root = MagicMock()
    app._ui_refresh_id = None
    app._refresh_ui = MagicMock()
    app._workspace = MagicMock()
    app._session = SimpleNamespace(legacy_encodings_to_report=MagicMock(return_value=found))
    app._dialogs = DialogQueue()
    return app


def _unreadable(rung: int):
    from clicknick.ladder.program import LegacyEncoding

    detail = "ClickNick cannot read this Compare."
    return LegacyEncoding(
        "subroutines/Conf_Compare.csv", "Conf_Compare", rung, "Compare", "", detail, True
    )


def test_rungs_clicknick_cannot_read_pop_up_without_offering_the_workspace(monkeypatch) -> None:
    app = _popup_app((_unreadable(4),))
    warn, ask = MagicMock(), MagicMock()
    monkeypatch.setattr("clicknick.app.messagebox.showwarning", warn)
    monkeypatch.setattr("clicknick.app.messagebox.askyesno", ask)

    app._report_legacy_encodings()

    ask.assert_not_called()
    assert warn.call_args.args[0] == "Paste Again"
    message = warn.call_args.args[1]
    assert message.startswith("ClickNick cannot copy these rungs from CLICK as they are:\n")
    assert "  Conf_Compare rung 4, Compare: ClickNick cannot read this Compare." in message
    assert "empty rung" in message
    assert message.endswith(
        "Click that rung's number in CLICK to select the rung. Then paste the rung again from "
        "your own copy of the program. Or fix it in CLICK. Ladder > Compare with > Folder on "
        "your own copy lists it in red."
    )
    assert "old encoding" not in message
    app._workspace.review_changes.assert_not_called()


def test_a_rung_that_syntax_check_splits_is_not_told_to_be_pasted_again(monkeypatch) -> None:
    from clicknick.ladder.program import LegacyEncoding

    detail = (
        "CLICK's Syntax Check splits this rung into 2 rungs. Run Syntax Check in CLICK, then "
        "save the project."
    )
    split = LegacyEncoding("main.csv", "Main Program", 2, "", "", detail, True)
    warn = MagicMock()
    monkeypatch.setattr("clicknick.app.messagebox.showwarning", warn)

    _popup_app((split,))._report_legacy_encodings()
    alone = warn.call_args.args[1]
    _popup_app((split, _unreadable(4)))._report_legacy_encodings()
    mixed = warn.call_args.args[1]

    assert alone.endswith(
        f"  Main Program rung 2: {detail}\n\nThe workspace holds an UNDECODED marker in place of"
        " each one. Inside a For loop, the workspace holds an empty rung instead."
    )
    assert "Paste" not in alone
    assert mixed.endswith(
        # Rung 2's line says to run Syntax Check, so the paste is only for rung 4
        "Do this in CLICK for each rung whose line does not say what to do: click its number to "
        "select the rung, and paste the rung again from your own copy of the program. Or fix the "
        "rung in CLICK. Ladder > Compare with > Folder on your own copy lists "
        "them in red."
    )


def test_a_program_csv_laddercodec_cannot_read_pops_up_too(monkeypatch) -> None:
    from clicknick.ladder.program import LegacyEncoding

    copy = LegacyEncoding("main.csv", "Main Program", None, "", "", "Invalid marker 'X'", True)
    app = _popup_app((copy,))
    warn = MagicMock()
    monkeypatch.setattr("clicknick.app.messagebox.showwarning", warn)

    app._report_legacy_encodings()

    message = warn.call_args.args[1]
    assert message.startswith(
        "ClickNick cannot read these programs in CLICK:\n\n  Main Program: Invalid marker"
    )
    assert message.endswith(
        "Paste them into CLICK again from your own copy, or fix them in CLICK. "
        "Ladder > Compare with > Folder on that copy lists them in red. To paste a program "
        "again, first delete all its rungs. In CLICK, click rung 1's number and press "
        "Shift+Down until the last rung is shaded too. Press Delete. Then paste the program."
    )
    assert "empty rung" not in message


def test_both_kinds_pop_up_together_and_offer_review_changes(monkeypatch) -> None:
    from clicknick.ladder.program import LegacyEncoding

    legacy = LegacyEncoding("main.csv", "Main Program", 12, "Math", "H70000", "it is stored...")
    app = _popup_app((legacy, _unreadable(4)))
    ask = MagicMock(return_value=True)
    monkeypatch.setattr("clicknick.app.messagebox.askyesno", ask)

    app._report_legacy_encodings()

    message = ask.call_args.args[1]
    assert "Conf_Compare rung 4" in message
    assert "Main Program rung 12, Math H70000" in message
    # Review Changes, which the box offers, says how to select each rung
    assert message.endswith(
        "Paste them into CLICK again. Review Changes lists them in red.\n\nOpen Review Changes now?"
    )
    app._workspace.review_changes.assert_called_once_with()


@pytest.mark.parametrize(
    ("width", "state", "shown"),
    [
        (260, "Clean", "Workspace - Clean"),
        (260, "6 changed rungs", "Workspace - 6 changed rungs"),
        (190, "6 changed rungs", "Workspace"),
        (260, "Run Tools > Repairs > System Nicknames", "Workspace"),
    ],
)
def test_the_workspace_legend_keeps_options_whole(tk_root, width, state, shown):
    import tkinter as tk
    from tkinter import ttk

    top = tk.Toplevel(tk_root)
    top.overrideredirect(True)
    top.attributes("-alpha", 0)
    top.geometry(f"{width}x150+-9000+-9000")
    try:
        group = ttk.LabelFrame(top, padding=10)
        header = ttk.Frame(group)
        title = ttk.Label(header)
        title.pack(side=tk.LEFT)
        button = ttk.Menubutton(header, text="Options")
        button.pack(side=tk.LEFT, padx=(8, 0))
        group.configure(labelwidget=header)
        ttk.Button(group, text="Review Changes").pack(fill=tk.X)
        group.pack(fill=tk.BOTH, expand=True)
        for _ in range(3):
            top.update()
            ClickNickApp._fit_legend(title, button, f"Workspace - {state}")
        top.update()

        assert title.cget("text") == shown
        assert button.winfo_width() == button.winfo_reqwidth()
        assert header.winfo_x() + button.winfo_x() + button.winfo_width() <= group.winfo_width()
    finally:
        top.destroy()


def test_the_status_line_runs_along_the_bottom_and_never_widens_the_window(tk_root) -> None:
    import tkinter as tk
    from tkinter import font, ttk

    top = tk.Toplevel(tk_root)
    top.overrideredirect(True)
    top.attributes("-alpha", 0)
    top.geometry("+-9000+-9000")
    try:
        app = ClickNickApp.__new__(ClickNickApp)
        app._request_ui_refresh = MagicMock()
        app.root = top
        app._default_font = font.nametofont("TkDefaultFont")
        app.status_var = tk.StringVar(master=top, value="Not connected")
        app._create_status_bar()
        ttk.Frame(top, width=300, height=100).pack(fill=tk.BOTH, expand=True)
        top.update()
        width = top.winfo_reqwidth()

        long_message = "Could not write the PLC name to Project.ini. " * 10
        app._update_status(long_message, "error")
        top.update()

        assert top.winfo_reqwidth() == width
        label = app.status_label
        assert label.cget("style") == "Error.TLabel"
        assert label.winfo_width() == top.winfo_width()
        assert label.winfo_rooty() + label.winfo_height() == top.winfo_rooty() + top.winfo_height()
        # The tooltip shows the whole message, because the line cuts it off.
        assert app._cut_off_status() == long_message

        app._update_status("Connected", "connected")
        top.update()

        assert label.cget("style") == "TLabel"
        assert app._cut_off_status() == ""
    finally:
        top.destroy()


def _restore_app(tmp_path, backup_time):
    analysis = SimpleNamespace(project_dir=tmp_path)
    app = SimpleNamespace(
        root=None,
        _project_session=lambda: SimpleNamespace(analysis=analysis),
        _report_no_project_session=MagicMock(),
        _live_server=MagicMock(),
        _update_status=MagicMock(),
    )
    workspace = WorkspaceController(app)
    workspace.review_changes = MagicMock()
    return app, workspace


def test_restore_edits_restores_the_backup_then_opens_review_changes(tmp_path, monkeypatch) -> None:
    import datetime as dt

    from clicknick import workspace_controller
    from clicknick.services import project_workspace

    when = dt.datetime(2026, 12, 8, 9, 30, tzinfo=dt.UTC)
    monkeypatch.setattr(project_workspace, "plc_backup_time", lambda _dir: when)
    asked: list[str] = []
    monkeypatch.setattr(
        workspace_controller.messagebox,
        "askokcancel",
        lambda _title, message, **_kw: asked.append(message) or True,
    )
    app, workspace = _restore_app(tmp_path, when)

    workspace.restore_edits()

    assert "Put back the edits backed up on 2026-12-08" in asked[0]
    app._live_server.dispatch_now.assert_called_once_with("restore")
    workspace.review_changes.assert_called_once_with()


def test_restore_edits_without_a_backup_restores_nothing(tmp_path, monkeypatch) -> None:
    from clicknick import workspace_controller
    from clicknick.services import project_workspace

    monkeypatch.setattr(project_workspace, "plc_backup_time", lambda _dir: None)
    shown: list[str] = []
    monkeypatch.setattr(
        workspace_controller.messagebox,
        "showinfo",
        lambda _title, message, **_kw: shown.append(message),
    )
    app, workspace = _restore_app(tmp_path, None)

    workspace.restore_edits()

    assert shown and "no backup of src\\plc yet" in shown[0]
    app._live_server.dispatch_now.assert_not_called()
    workspace.review_changes.assert_not_called()


def _offer_app(tmp_path, *, modified, differs, monkeypatch):
    from clicknick.live import rung_commands
    from clicknick.services import project_workspace

    monkeypatch.setattr(project_workspace, "plc_source_is_modified", lambda _dir: modified)
    monkeypatch.setattr(rung_commands, "backup_differs_from_click", lambda _p, _c: differs)
    session = SimpleNamespace(
        analysis=SimpleNamespace(project_dir=tmp_path),
        saved_program=lambda: SimpleNamespace(csv_dir=tmp_path / "csv"),
    )
    app = SimpleNamespace(
        root=None,
        _project_session=lambda: session,
        _report_no_project_session=MagicMock(),
        _live_server=MagicMock(),
        _update_status=MagicMock(),
    )
    workspace = WorkspaceController(app)
    workspace.restore_edits = MagicMock(return_value=True)
    workspace.status = MagicMock(return_value=SimpleNamespace(changed_rungs=0, label="Clean"))
    return app, workspace


def test_review_changes_offers_a_backup_with_rungs_that_click_lacks(tmp_path, monkeypatch):
    app, workspace = _offer_app(tmp_path, modified=False, differs=True, monkeypatch=monkeypatch)

    workspace.review_changes()

    assert "holds no edits to review" in workspace.restore_edits.call_args.kwargs["question"]
    app._live_server.dispatch_now.assert_not_called()  # The restore opened Review Changes


@pytest.mark.parametrize(("modified", "differs"), [(True, True), (False, False)])
def test_review_changes_offers_no_backup_when_there_is_nothing_to_put_back(
    tmp_path, monkeypatch, modified, differs
):
    app, workspace = _offer_app(
        tmp_path, modified=modified, differs=differs, monkeypatch=monkeypatch
    )

    workspace.review_changes()

    workspace.restore_edits.assert_not_called()
    app._live_server.dispatch_now.assert_called_once_with("rung apply")


def test_review_changes_warns_when_rung_apply_stages_no_tags(tmp_path, monkeypatch):
    from clicknick import workspace_controller
    from clicknick.live.tag_commands import TAGS_NOT_STAGED

    app, workspace = _offer_app(tmp_path, modified=True, differs=False, monkeypatch=monkeypatch)
    note = f"{TAGS_NOT_STAGED} The workspace has no nicknames.pyrung.csv."
    app._live_server.dispatch_now.return_value = f"OK: wrote ladder CSVs\nNOTE: {note}"
    shown: list[str] = []
    monkeypatch.setattr(
        workspace_controller.messagebox,
        "showwarning",
        lambda _title, message, **_kw: shown.append(message),
    )

    workspace.review_changes()

    assert shown == [note]


# -- Review Changes is disabled while there is nothing to review ---------------------


def _review_controller(tmp_path, *, backup: bool, store=None):
    """Return (app, workspace): a connected project whose workspace is *tmp_path*.

    With *backup*, the workspace holds a backup of src/plc. *store* is the loaded data.
    """
    from clicknick.services.project_workspace import plc_backup_dir

    if backup:
        plc_backup_dir(tmp_path).mkdir(parents=True)
        (plc_backup_dir(tmp_path) / "main.py").write_text("", encoding="utf-8")
    session = SimpleNamespace(
        analysis=SimpleNamespace(project_dir=tmp_path, generation=1),
        saved_program=lambda: SimpleNamespace(csv_dir=tmp_path / "csv"),
        backup_offer=None,
    )
    root = MagicMock()
    # The backup check's thread posts its answer here. A test runs it with app.ui.pump().
    ui = UiInbox(root, APP_POST_PUMP_MS)
    app = SimpleNamespace(
        root=root,
        ui=ui,
        post_to_ui=ui.post,
        _project_session=lambda: session,
        _request_ui_refresh=MagicMock(),
        _get_store=lambda: store,
    )
    return app, WorkspaceController(app)


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (WorkspaceStatus(WorkspaceState.UNAVAILABLE, "Unavailable"), "disabled"),
        (WorkspaceStatus(WorkspaceState.CLEAN, "Clean"), "disabled"),
        (WorkspaceStatus(WorkspaceState.MODIFIED, "6 changed rungs", changed_rungs=6), "normal"),
        # src/plc holds edits that no Review Changes has counted yet.
        (WorkspaceStatus(WorkspaceState.MODIFIED, "Modified"), "normal"),
        # A click says why Review Changes cannot open yet.
        (WorkspaceStatus(WorkspaceState.PREPARING, "Preparing"), "normal"),
        (WorkspaceStatus(WorkspaceState.FAILED, "Could not build the workspace"), "normal"),
    ],
)
def test_review_changes_follows_the_workspace_status(tmp_path, status, state) -> None:
    _app, workspace = _review_controller(tmp_path, backup=False)
    button, menu = MagicMock(), MagicMock()
    menu.index.return_value = 0
    workspace.add_review_button(button)
    workspace.add_review_entry(menu)

    workspace.refresh_review_state(status)

    button.configure.assert_called_once_with(state=state)
    menu.entryconfigure.assert_called_once_with(0, state=state)
    assert menu.add_command.call_args.kwargs["label"] == "Review Changes"


@pytest.mark.parametrize("differs", [True, False])
def test_a_clean_workspace_keeps_review_changes_while_the_backup_would_be_offered(
    monkeypatch, tmp_path, differs
) -> None:
    app, workspace = _review_controller(tmp_path, backup=True)
    checks = MagicMock(return_value=differs)
    monkeypatch.setattr("clicknick.live.rung_commands.backup_differs_from_click", checks)
    threads = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.threading.Thread", threads)
    clean = WorkspaceStatus(WorkspaceState.CLEAN, "Clean")

    # Until the check returns, a click may still offer the backup.
    assert workspace.review_changes_state(clean) == "normal"
    threads.return_value.start.assert_called_once_with()
    threads.call_args.kwargs["target"]()
    checks.assert_called_once_with(tmp_path, tmp_path / "csv")
    assert app.ui.pump() == 1

    app._request_ui_refresh.assert_called_once_with()
    assert workspace.review_changes_state(clean) == ("normal" if differs else "disabled")
    # The answer is kept until the backup or CLICK's save changes.
    threads.return_value.start.assert_called_once_with()


def test_a_backup_replaced_without_a_build_makes_review_changes_check_again(
    monkeypatch, tmp_path
) -> None:
    import datetime as dt

    from clicknick.services.project_workspace import PLC_BACKUP_TIME_PATH

    app, workspace = _review_controller(tmp_path, backup=True)
    (tmp_path / PLC_BACKUP_TIME_PATH).write_text(
        dt.datetime(2026, 12, 1, tzinfo=dt.UTC).isoformat(), encoding="utf-8"
    )
    checks = MagicMock(return_value=False)
    monkeypatch.setattr("clicknick.live.rung_commands.backup_differs_from_click", checks)
    threads = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.threading.Thread", threads)
    clean = WorkspaceStatus(WorkspaceState.CLEAN, "Clean")
    workspace.review_changes_state(clean)
    threads.call_args.kwargs["target"]()
    assert app.ui.pump() == 1
    assert workspace.review_changes_state(clean) == "disabled"

    # clicknick-cli backup replaces the backup. No build runs.
    (tmp_path / PLC_BACKUP_TIME_PATH).write_text(
        dt.datetime(2026, 12, 2, tzinfo=dt.UTC).isoformat(), encoding="utf-8"
    )

    assert workspace.review_changes_state(clean) == "normal"
    assert threads.return_value.start.call_count == 2


def test_the_backup_check_ends_with_its_session(monkeypatch, tmp_path) -> None:
    app, workspace = _review_controller(tmp_path, backup=True)
    monkeypatch.setattr(
        "clicknick.live.rung_commands.backup_differs_from_click", MagicMock(return_value=False)
    )
    threads = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.threading.Thread", threads)
    clean = WorkspaceStatus(WorkspaceState.CLEAN, "Clean")
    workspace.review_changes_state(clean)
    threads.call_args.kwargs["target"]()
    assert app.ui.pump() == 1
    assert workspace.review_changes_state(clean) == "disabled"

    # Another connection to the same project has no answer yet, so it checks again.
    session = app._project_session()
    fresh = SimpleNamespace(
        analysis=session.analysis, saved_program=session.saved_program, backup_offer=None
    )
    app._project_session = lambda: fresh

    assert workspace.review_changes_state(clean) == "normal"
    assert threads.return_value.start.call_count == 2


def test_a_clean_workspace_without_a_backup_disables_review_changes_without_a_check(
    monkeypatch, tmp_path
) -> None:
    _app, workspace = _review_controller(tmp_path, backup=False)
    threads = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.threading.Thread", threads)

    assert workspace.review_changes_state(WorkspaceStatus(WorkspaceState.CLEAN, "Clean")) == (
        "disabled"
    )
    threads.assert_not_called()


class _Source:
    """A data source with no rows, for an AddressStore in memory."""

    supports_used_field = True
    file_path = "test.mdb"
    is_read_only = False

    def load_all_addresses(self):
        return {}

    def save_changes(self, rows, _changed_fields):
        return len(rows)


def _store():
    from clicknick.data.address_store import AddressStore
    from clicknick.utils import mdb_operations

    _Source.stored_row = staticmethod(mdb_operations.stored_row)
    store = AddressStore(_Source())
    store.load_initial_data()
    return store


def test_unsynced_edits_keep_review_changes_on_a_clean_workspace(monkeypatch, tmp_path) -> None:
    from pyclickplc.addresses import get_addr_key

    store = _store()
    app, workspace = _review_controller(tmp_path, backup=False, store=store)
    threads = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.threading.Thread", threads)
    clean = WorkspaceStatus(WorkspaceState.CLEAN, "Clean")
    assert workspace.review_changes_state(clean) == "disabled"

    with store.edit_session("Nickname") as session:
        session.set_field(get_addr_key("C", 1), "nickname", "Count")

    # Review Changes shows the edits under Tags.
    assert workspace.review_changes_state(clean) == "normal"
    # Without a workspace, Review Changes cannot open, so it stays disabled.
    unavailable = WorkspaceStatus(WorkspaceState.UNAVAILABLE, "Unavailable")
    assert workspace.review_changes_state(unavailable) == "disabled"
    threads.assert_not_called()


def test_the_main_window_refreshes_when_unsynced_edits_start_and_end() -> None:
    from pyclickplc.addresses import get_addr_key

    store = _store()
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app._get_store = lambda: store
    app._store_had_edits = False
    store.add_observer(app._on_store_changed)
    c1, c2 = get_addr_key("C", 1), get_addr_key("C", 2)

    with store.edit_session("Nickname") as session:
        session.set_field(c1, "nickname", "Count")
    app._request_ui_refresh.assert_called_once_with()

    # A second edit changes nothing that the main window shows.
    with store.edit_session("Nickname") as session:
        session.set_field(c2, "nickname", "Total")
    app._request_ui_refresh.assert_called_once_with()

    store.discard_all_changes()
    assert app._request_ui_refresh.call_count == 2


# -- Review Changes follows src/plc on disk ---------------------------------------


def _clean_workspace(tmp_path):
    """Return a workspace folder whose src/plc holds what the last build generated."""
    from clicknick.services.project_workspace import plc_source_dir, record_generated_plc_source

    source = plc_source_dir(tmp_path)
    source.mkdir(parents=True)
    (source / "main.py").write_text("# main\n", encoding="utf-8")
    record_generated_plc_source(tmp_path)
    return tmp_path


def _app_on_workspace(project_dir):
    """Return a ClickNickApp, without Tk, connected to a project built into *project_dir*."""
    from clicknick.services.analysis_service import AnalysisStatus

    app = ClickNickApp.__new__(ClickNickApp)
    app.root = MagicMock()
    app._ui_refresh_id = None
    for name in (
        "workspace_status_var",
        "workspace_detail_var",
        "workspace_group_title_var",
        "project_name_var",
        "mirror_status_var",
        "mirror_detail_var",
        "mirror_path_var",
        "workspace_folder_var",
        "plc_name_var",
        "generated_dir_var",
        "workspace_config_path_var",
        "last_regenerated_var",
        "last_backup_var",
        "test_group_title_var",
        "simulation_action_var",
    ):
        setattr(app, name, MagicMock())
    app._workspace_refresh_after_id = None
    app._main_window_active = True
    app._workspace = WorkspaceController(app)
    app._session = SimpleNamespace(
        click=ClickConnection("1", 2, "Example.ckp"),
        pairing=WorkspacePairing(),
        analysis=SimpleNamespace(
            status=AnalysisStatus.READY,
            project_dir=project_dir,
            generation=1,
            system_nickname_repairs=(),
        ),
        saved_program=lambda: SimpleNamespace(csv_dir=None),
        plc_name=lambda: "Conveyor",
        synced_pending=0,
        staged_rungs=0,
        simulation=None,
        has_database=True,
    )
    app._data = None
    # Assigning _session and _data requested a refresh. Start with none waiting.
    app._ui_refresh_id = None
    app.root.after_idle.reset_mock()
    button = MagicMock()
    app._workspace.add_review_button(button)
    return app, button


def _run_requested_refresh(app) -> None:
    """Run the refresh that the app requested from Tk's idle queue."""
    callback = app.root.after_idle.call_args.args[0]
    app.root.after_idle.reset_mock()
    callback()


def test_an_edit_in_src_plc_enables_review_changes_when_the_user_comes_back(tmp_path) -> None:
    project_dir = _clean_workspace(tmp_path)
    app, button = _app_on_workspace(project_dir)
    app._on_activate(SimpleNamespace(widget=app.root))
    _run_requested_refresh(app)
    button.configure.assert_called_with(state="disabled")

    # The user edits src/plc in an editor, then comes back to ClickNick.
    (project_dir / "src" / "plc" / "main.py").write_text("# edited\n", encoding="utf-8")
    app._on_activate(SimpleNamespace(widget=app.root))
    _run_requested_refresh(app)

    button.configure.assert_called_with(state="normal")


def test_the_workspace_menu_updates_review_changes_as_it_opens(tmp_path) -> None:
    project_dir = _clean_workspace(tmp_path)
    app, button = _app_on_workspace(project_dir)
    (project_dir / "src" / "plc" / "main.py").write_text("# edited\n", encoding="utf-8")

    app._workspace.refresh_review_now()

    button.configure.assert_called_once_with(state="normal")


def test_the_watch_notices_an_edit_in_src_plc_while_clicknick_stays_in_front(tmp_path) -> None:
    import os

    from clicknick.connection_controller import SOURCE_CHECK_TICKS, ConnectionController

    project_dir = _clean_workspace(tmp_path)
    app, button = _app_on_workspace(project_dir)
    app.detector = SimpleNamespace(
        check_window_exists=lambda _pid: True,
        get_window_title=lambda _hwnd: "CLICK Programming Software - Example.ckp",
    )
    app._session.project_unloaded = False
    app._session.hide_overlay = MagicMock()
    connection = ConnectionController(app)
    connection.monitoring = False

    def ticks(count: int) -> None:
        for _ in range(count):
            connection._monitor_task()

    # The first look records src/plc as it is.
    ticks(SOURCE_CHECK_TICKS)
    _run_requested_refresh(app)
    ticks(SOURCE_CHECK_TICKS)
    app.root.after_idle.assert_not_called()

    main = project_dir / "src" / "plc" / "main.py"
    main.write_text("# edited, longer\n", encoding="utf-8")
    os.utime(main, ns=(main.stat().st_atime_ns, main.stat().st_mtime_ns + 10**9))
    ticks(SOURCE_CHECK_TICKS - 1)
    app.root.after_idle.assert_not_called()
    ticks(1)
    _run_requested_refresh(app)

    button.configure.assert_called_with(state="normal")


def _watched_app(project_dir):
    """Return (app, connection): an app on *project_dir* and its connection watch."""
    from clicknick.connection_controller import ConnectionController

    app, _button = _app_on_workspace(project_dir)
    app.detector = SimpleNamespace(
        check_window_exists=lambda _pid: True,
        get_window_title=lambda _hwnd: "CLICK Programming Software - Example.ckp",
    )
    app._session.project_unloaded = False
    app._session.overlay = None
    app._session.hide_overlay = MagicMock()
    connection = ConnectionController(app)
    connection.monitoring = False
    return app, connection


def test_the_watch_skips_src_plc_while_another_window_is_active(monkeypatch, tmp_path) -> None:
    from clicknick.connection_controller import SOURCE_CHECK_TICKS

    app, connection = _watched_app(_clean_workspace(tmp_path))
    stamps = MagicMock(return_value=())
    monkeypatch.setattr("clicknick.services.project_workspace.plc_source_stamp", stamps)

    app._on_deactivate(SimpleNamespace(widget=app.root))
    for _ in range(SOURCE_CHECK_TICKS * 3):
        connection._monitor_task()
    stamps.assert_not_called()

    # Coming back requests a refresh, and the watch looks again.
    app._on_activate(SimpleNamespace(widget=app.root))
    for _ in range(SOURCE_CHECK_TICKS):
        connection._monitor_task()
    stamps.assert_called_once()


def test_an_error_in_the_look_at_src_plc_still_shows_popups(monkeypatch, tmp_path) -> None:
    from clicknick.connection_controller import SOURCE_CHECK_TICKS

    app, connection = _watched_app(_clean_workspace(tmp_path))
    monkeypatch.setattr(
        "clicknick.services.project_workspace.plc_source_stamp",
        MagicMock(side_effect=PermissionError("share is gone")),
    )
    connection.monitoring = True
    app._data = SimpleNamespace(confirming_close=0)
    popups = MagicMock()
    monkeypatch.setattr(connection, "_handle_popup_detection", popups)

    for _ in range(SOURCE_CHECK_TICKS):
        connection._monitor_task()

    assert popups.call_count == SOURCE_CHECK_TICKS


def test_a_status_message_with_line_breaks_shows_on_one_line() -> None:
    app = ClickNickApp.__new__(ClickNickApp)
    app._request_ui_refresh = MagicMock()
    app.status_var = MagicMock()
    app.status_label = MagicMock()

    app._update_status("Could not build.\nFix the rung.", "error")

    app.status_var.set.assert_called_once_with("Could not build. Fix the rung.")


def test_a_backup_check_that_fails_or_outlives_the_window_raises_nothing(
    monkeypatch, tmp_path
) -> None:
    app, workspace = _review_controller(tmp_path, backup=True)
    monkeypatch.setattr(
        "clicknick.live.rung_commands.backup_differs_from_click",
        MagicMock(side_effect=RuntimeError("export crashed")),
    )
    threads = MagicMock()
    monkeypatch.setattr("clicknick.workspace_controller.threading.Thread", threads)

    assert workspace.review_changes_state(WorkspaceStatus(WorkspaceState.CLEAN, "Clean")) == (
        "normal"
    )
    # ClickNick closes before the check ends.
    app.ui.close(run_pending=False)
    app.root.reset_mock()
    threads.call_args.kwargs["target"]()

    # The thread calls no Tk, and its answer is dropped.
    app.root.after.assert_not_called()
    assert app.ui.pump() == 0
    app._request_ui_refresh.assert_not_called()
