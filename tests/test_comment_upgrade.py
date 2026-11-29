"""Upgrade Project rewrites old annotation forms with pyrung's migrations, staged for review."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pyclickplc.addresses import get_addr_key

from clicknick.data.address_store import AddressStore
from clicknick.live.dispatch import DispatchContext, dispatch
from clicknick.models.address_row import AddressRow
from clicknick.services.annotation_service import AnnotationService
from clicknick.services.comment_upgrade_service import (
    find_comment_upgrades,
    stage_comment_upgrades,
)
from clicknick.utils import mdb_operations

ENCODER = "[link=Run, profile=pulse:on_dwell=8ms|off_dwell=8ms] Encoder"
LEVEL = "<Tank:block> [profile=ramp:up=0.8|down=-0.05, link=Fill] Level"
STUCK = "[link=Heat, profile=approach:toward=180] Oven"


class MockDataSource:
    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    file_path = "test.mdb"
    is_read_only = False
    is_database = True

    def __init__(self, rows):
        self.rows = rows

    def load_all_addresses(self):
        return self.rows

    def save_changes(self, rows, changed_fields):
        return len(rows)


def _store(comments: dict[tuple[str, int], str]) -> AddressStore:
    rows = {
        get_addr_key(bank, address): AddressRow(
            memory_type=bank, address=address, nickname=f"Tag_{bank}{address}", comment=comment
        )
        for (bank, address), comment in comments.items()
    }
    store = AddressStore(MockDataSource(rows))
    store.load_initial_data()
    return store


def _comment(store: AddressStore, bank: str, address: int) -> str:
    row = store.get_visible_row(get_addr_key(bank, address))
    assert row is not None
    return row.comment


def test_pyrung_refuses_an_old_form_and_names_the_upgrade():
    from pyrung.click import OldCommentFormError

    with pytest.raises(OldCommentFormError, match="Upgrade Project") as raised:
        AnnotationService.decompose_comment(ENCODER)
    assert raised.value.code == "OLD_COMMENT_FORM"


def test_finding_upgrades_changes_nothing():
    store = _store({("X", 1): ENCODER, ("X", 2): "[link=Run, on_delay=1s] Aux", ("X", 3): ""})
    (upgrade,) = find_comment_upgrades(store)
    assert upgrade.display_address == "X001"
    assert upgrade.replacement == "[link=Run, flasher_on=8ms, flasher_off=8ms] Encoder"
    assert upgrade.problem == ""
    assert upgrade.staged
    assert not store.has_unsaved_changes()


def test_every_upgrade_is_staged_in_one_edit_session():
    store = _store({("X", 1): ENCODER, ("DF", 1): LEVEL, ("X", 2): "Plain [note]"})
    upgrades = stage_comment_upgrades(store)

    assert len(upgrades) == 2
    assert _comment(store, "X", 1) == "[link=Run, flasher_on=8ms, flasher_off=8ms] Encoder"
    assert _comment(store, "DF", 1) == (
        "<Tank:block> [ramp_on=0.8, ramp_off=-0.05, link=Fill] Level"
    )
    assert _comment(store, "X", 2) == "Plain [note]"
    # A single undo reverts every upgrade.
    assert store.get_undo_description() == "Upgrade Project annotations"
    store.undo()
    assert _comment(store, "X", 1) == ENCODER
    assert _comment(store, "DF", 1) == LEVEL
    # After redo, each upgraded comment decomposes in the current form.
    store.redo()
    for bank, address in (("X", 1), ("DF", 1)):
        AnnotationService.decompose_comment(_comment(store, bank, address))


def test_a_form_no_migration_reads_is_reported_not_staged():
    store = _store({("DF", 2): STUCK})
    (upgrade,) = stage_comment_upgrades(store)
    assert not upgrade.staged
    assert upgrade.problem == "the old setting profile=approach:toward=180 has no upgrade"
    assert not store.has_unsaved_changes()


def test_a_rewrite_pyrung_still_refuses_is_reported_not_staged():
    two_kinds = "[link=Run, on_delay=1s, profile=ramp:up=1] Level"
    store = _store({("DF", 3): two_kinds, ("X", 1): ENCODER})
    upgrades = {upgrade.display_address: upgrade for upgrade in stage_comment_upgrades(store)}
    assert not upgrades["DF3"].staged
    assert "two kinds" in upgrades["DF3"].problem
    assert _comment(store, "DF", 3) == two_kinds
    assert upgrades["X001"].staged


def test_cli_upgrade_project_stages_and_opens_changed():
    store = _store({("X", 1): ENCODER, ("DF", 2): STUCK})
    opened: list[str] = []

    result = dispatch(
        DispatchContext(store=store, show_address_editor=opened.append), "tag upgrade-project"
    )

    assert result.splitlines()[:4] == [
        "OK: 1 comment upgrade staged",
        f"X001: {ENCODER!r} -> '[link=Run, flasher_on=8ms, flasher_off=8ms] Encoder'",
        "DF2: ClickNick cannot upgrade this comment."
        " Fix it by hand: the old setting profile=approach:toward=180 has no upgrade",
        "Review them in the Address Editor under Changed, then Sync them.",
    ]
    assert opened == ["changed"]


def test_cli_upgrade_project_with_nothing_to_do():
    store = _store({("X", 1): "[link=Run, on_delay=1s] Aux"})
    result = dispatch(DispatchContext(store=store), "tag upgrade-project")
    assert result == "upgrade project: every annotation is in the current form"
    assert not store.has_unsaved_changes()


def _app(store):
    from clicknick.app import ClickNickApp

    app = ClickNickApp.__new__(ClickNickApp)
    app._get_store = MagicMock(return_value=store)
    app._open_address_editor = MagicMock()
    app._update_status = MagicMock()
    app.repairs_menu = MagicMock()
    app._repairs_upgrade_project_index = 1
    app.root = SimpleNamespace()
    return app


def test_the_repairs_entry_is_enabled_while_an_old_form_remains():
    store = _store({("X", 1): ENCODER})
    app = _app(store)
    app._refresh_upgrade_entry()
    app.repairs_menu.entryconfigure.assert_called_with(1, state="normal")

    app._upgrade_project()
    app._open_address_editor.assert_called_once_with("changed")
    assert app._update_status.call_args.args[0] == (
        "Staged 1 comment upgrade. Review it in the Address Editor, then Sync."
    )

    app._refresh_upgrade_entry()
    app.repairs_menu.entryconfigure.assert_called_with(1, state="disabled")


def test_the_repairs_entry_lists_comments_to_fix_by_hand(monkeypatch):
    from clicknick import app as app_module

    warnings: list[str] = []
    monkeypatch.setattr(
        app_module.messagebox, "showwarning", lambda _title, text, **_kw: warnings.append(text)
    )
    app = _app(_store({("DF", 2): STUCK}))
    app._upgrade_project()
    assert warnings and warnings[0].endswith(
        "DF2: the old setting profile=approach:toward=180 has no upgrade"
    )
    app._open_address_editor.assert_not_called()
    assert app._update_status.call_args.args[0] == "No comment upgrade staged"


@pytest.fixture(scope="module")
def tk_root():
    """Yield one Tk root for the whole module. A root for each test fails intermittently."""
    tk = pytest.importorskip("tkinter")
    # Creating a root after another module destroyed its own sometimes fails to find
    # init.tcl. A second try works, and only a real lack of a display should skip.
    for attempt in range(3):
        try:
            root = tk.Tk()
            break
        except tk.TclError as exc:  # pragma: no cover - depends on the machine
            if attempt == 2:
                pytest.skip(f"no Tk display available: {exc}")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


def test_opening_the_repairs_menu_refreshes_the_upgrade_entry(tk_root):
    from clicknick.app import ClickNickApp
    from clicknick.config import AppSettings
    from clicknick.workspace_controller import WorkspaceController

    app = ClickNickApp.__new__(ClickNickApp)
    app.root = tk_root
    app.settings = AppSettings()
    app._workspace = WorkspaceController(SimpleNamespace(_session=None))
    app._refresh_upgrade_entry = MagicMock()
    app._create_menu_bar()
    menubar = tk_root.nametowidget(tk_root.cget("menu"))
    try:
        assert app.repairs_menu.entrycget(1, "label") == "Upgrade Project"
        # Redraw Ladder on Sync follows Redraw Nicknames in CLICK, checked by default.
        setting = app._tools_redraw_index + 1
        assert app.tools_menu.type(setting) == "checkbutton"
        assert app.tools_menu.entrycget(setting, "label") == "Redraw Ladder on Sync"
        assert app.settings.redraw_on_sync
        tk_root.tk.eval(app.repairs_menu.cget("postcommand"))
        app._refresh_upgrade_entry.assert_called_once_with()
        # Each entry that the workspace controller tracks is one it added, with the same label.
        assert app._workspace._open_entries
        for menu, index in app._workspace._open_entries:
            assert menu.entrycget(index, "label") == "Open Temporary Workspace"
    finally:
        # A menubar left on a Windows root breaks the Tk roots and menus of later modules.
        tk_root.config(menu="")
        menubar.destroy()
