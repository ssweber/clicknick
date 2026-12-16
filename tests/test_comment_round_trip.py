"""Every part of an Address Comment and a nickname row survives ClickNick's paths through pyrung.

The rows hold a block marker with a colour and its end marker, another tool's marker before
a known flag, a flag that pyrung does not read after a known one, an empty comment, and a
retentive row with an initial value.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from pyclickplc.addresses import get_addr_key
from pyclickplc.banks import DataType

from clicknick.data.address_store import AddressStore
from clicknick.data.data_source import CsvDataSource
from clicknick.live import rung_commands
from clicknick.live.dispatch import DispatchContext, dispatch
from clicknick.models.address_row import AddressRow
from clicknick.services.annotation_service import AnnotationService
from clicknick.utils import mdb_operations

# (address, nickname, comment, initial value, retentive, data type)
_ROWS = [
    ("DS", 10, "Recipe_First", '<Recipe:block bg="Red">', "", False, DataType.INT),
    ("DS", 11, "Recipe_Mid", "", "", False, DataType.INT),
    ("DS", 12, "Recipe_Last", "</Recipe:block>", "", False, DataType.INT),
    ("DS", 20, "Cmd_Param", '<Cmd.Params bg="Green"> [readonly] text', "", False, DataType.INT),
    ("C", 1, "Motor", "[readonly, lock] Motor", "", False, DataType.BIT),
    ("C", 2, "Pump", "[readonly, spare] Pump", "", False, DataType.BIT),
    ("C", 3, "Blank", "", "", False, DataType.BIT),
    ("DS", 30, "Speed_Kept", "Speed that power loss keeps", "5", True, DataType.INT),
    ("DS", 31, "Speed_Start", "Speed at power-on", "7", False, DataType.INT),
]

_COMMENTS = sorted({comment for _m, _a, _n, comment, *_rest in _ROWS})


def _address_rows() -> dict[int, AddressRow]:
    return {
        get_addr_key(memory_type, address): AddressRow(
            memory_type,
            address,
            nickname=nickname,
            comment=comment,
            initial_value=initial,
            retentive=retentive,
            data_type=data_type,
        )
        for memory_type, address, nickname, comment, initial, retentive, data_type in _ROWS
    }


class _DataSource:
    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    file_path = "test.mdb"
    is_read_only = False
    is_database = True

    def __init__(self, rows):
        self.rows = rows

    def load_all_addresses(self):
        return dict(self.rows)

    def save_changes(self, rows, changed_fields):
        return len(rows)


class _Analysis:
    is_available = True

    def __init__(self, project_dir):
        self.project_dir = project_dir


def _build(tmp_path, monkeypatch, rows, *, replace_edits=False):
    """Build the workspace from *rows* as a CLICK save does. Return the build's program.

    If *replace_edits* is True, build as Reload from CLICK does.
    """
    from pyrung import Program, copy, out, rung
    from pyrung.click import ClickBlocks, TagMap, pyrung_to_ladder

    from clicknick.services import analysis_service

    blocks = ClickBlocks()
    with Program() as program:
        with rung(blocks.c[1]):
            out(blocks.c[3])
        with rung():
            copy(blocks.ds[10], blocks.ds[11])
            copy(blocks.ds[30], blocks.ds[20])
            copy(blocks.ds[31], blocks.ds[12])
    bundle = pyrung_to_ladder(program, TagMap([], include_system=False))
    monkeypatch.setattr(
        "clicknick.ladder.program.program_save",
        lambda _source, destination, *, index: bundle.write(destination),
    )
    monkeypatch.setattr(analysis_service, "_read_nickname_rows", lambda _db: rows)
    click_folder = tmp_path / "click"
    click_folder.mkdir(exist_ok=True)
    _dataview, built, project, _tag_maps = analysis_service._build_graph(
        click_folder, click_folder / "SC_.mdb", tmp_path / "workspace", replace_edits=replace_edits
    )
    return built, project


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    rows = _address_rows()
    with pytest.warns(UserWarning, match="'spare'"):
        _program, project = _build(tmp_path, monkeypatch, rows)
    store = AddressStore(_DataSource(rows))
    store.load_initial_data()
    return store, DispatchContext(store=store, analysis=_Analysis(project))


def _fields(rows) -> dict[int, tuple[str, str, str, bool]]:
    return {
        key: (row.nickname, row.comment, row.initial_value, row.retentive)
        for key, row in rows.items()
    }


def _comment(store, memory_type, address) -> str:
    return store.get_visible_row(get_addr_key(memory_type, address)).comment


def _edit_tags_py(project, old: str, new: str) -> None:
    tags = project / "src" / "plc" / "tags.py"
    text = tags.read_text(encoding="utf-8")
    assert text.count(old) == 1, text
    tags.write_text(text.replace(old, new), encoding="utf-8")


@pytest.mark.parametrize("comment", _COMMENTS)
def test_the_annotation_service_writes_each_comment_back_as_it_was(comment):
    block_tag, meta, text = AnnotationService.decompose_comment(comment)

    assert AnnotationService.recompose_comment(block_tag, meta, text) == comment


def test_rung_apply_exports_every_row_as_the_build_read_it(workspace):
    _store, ctx = workspace
    project = ctx.analysis.project_dir

    output = rung_commands._run_export(project)

    imported = CsvDataSource(str(project / "nicknames.csv")).load_all_addresses()
    exported = CsvDataSource(str(output / "nicknames.csv")).load_all_addresses()
    assert _fields(exported) == _fields(imported)
    assert _fields(imported)[get_addr_key("DS", 30)] == (
        "Speed_Kept",
        "Speed that power loss keeps",
        "5",
        True,
    )
    assert {row.comment for row in exported.values()} >= set(_COMMENTS)


def test_each_build_replaces_the_first_export(tmp_path, monkeypatch):
    """Each build writes nicknames.pyrung.csv again, so that it matches the build's src/plc."""
    rows = _address_rows()
    with pytest.warns(UserWarning):
        _program, project = _build(tmp_path, monkeypatch, rows)
    first_export = project / "nicknames.pyrung.csv"
    assert "Motor" in first_export.read_text(encoding="cp1252")

    key = get_addr_key("C", 1)
    rows[key] = AddressRow("C", 1, nickname="Mixer", comment="[lock] Mixer")
    with pytest.warns(UserWarning):
        _build(tmp_path, monkeypatch, rows)

    exported = CsvDataSource(str(first_export)).load_all_addresses()
    assert exported[key].nickname == "Mixer"
    assert exported[key].comment == "[lock] Mixer"


def test_tag_apply_finds_no_change_in_an_unedited_workspace(workspace):
    from clicknick.services.project_workspace import (
        EXPORT_STAMP_NAME,
        export_matches_stamp,
        plc_source_dir,
        plc_source_is_modified,
    )

    store, ctx = workspace
    project = ctx.analysis.project_dir

    # The build's stamp in src/plc names its export, and is not an edit
    assert (plc_source_dir(project) / EXPORT_STAMP_NAME).is_file()
    assert export_matches_stamp(project)
    assert not plc_source_is_modified(project)
    assert "no changes" in dispatch(ctx, "tag apply")
    assert store.get_dirty_keys() == set()

    # An edit to tags.py leaves the stamp alone
    _edit_tags_py(project, "name='Motor',", "name='Motor', public=True,")
    assert export_matches_stamp(project)
    assert "1 tag changed" in dispatch(ctx, "tag apply")


def test_tag_apply_keeps_the_parts_that_pyrung_does_not_read(workspace):
    store, ctx = workspace
    project = ctx.analysis.project_dir
    _edit_tags_py(project, "name='Motor',", "name='Motor', public=True,")
    _edit_tags_py(project, "name='Pump', comment='Pump'", "name='Pump', comment='Main pump'")
    _edit_tags_py(project, "comment='text'", "comment='new text'")

    assert "3 tags changed" in dispatch(ctx, "tag apply")

    assert _comment(store, "C", 1) == "[readonly, public, lock] Motor"
    assert _comment(store, "C", 2) == "[readonly, spare] Main pump"
    assert _comment(store, "DS", 20) == '<Cmd.Params bg="Green"> [readonly] new text'
    assert _comment(store, "DS", 10) == '<Recipe:block bg="Red">'
    assert _comment(store, "DS", 12) == "</Recipe:block>"
    assert store.get_dirty_keys() == {
        get_addr_key("C", 1),
        get_addr_key("C", 2),
        get_addr_key("DS", 20),
    }


def test_tag_apply_keeps_the_parts_that_tags_py_leaves_out(workspace):
    """A rewrite of tags.py, such as an agent's, that leaves out every comment_extra=."""
    store, ctx = workspace
    tags = ctx.analysis.project_dir / "src" / "plc" / "tags.py"
    text = tags.read_text(encoding="utf-8")
    assert text.count("comment_extra=") == 4, text
    tags.write_text(re.sub(r",? ?comment_extra='[^']*'", "", text), encoding="utf-8")

    assert "no changes" in dispatch(ctx, "tag apply")

    assert _comment(store, "C", 1) == "[readonly, lock] Motor"
    assert _comment(store, "C", 2) == "[readonly, spare] Pump"
    assert _comment(store, "DS", 20) == '<Cmd.Params bg="Green"> [readonly] text'
    assert _comment(store, "DS", 10) == '<Recipe:block bg="Red">'
    assert store.get_dirty_keys() == set()


def test_tag_apply_stages_an_added_flag_that_pyrung_does_not_read(workspace):
    store, ctx = workspace
    _edit_tags_py(
        ctx.analysis.project_dir, "comment_extra='[lock]'", "comment_extra='[lock, spare]'"
    )

    assert "1 tag changed" in dispatch(ctx, "tag apply")

    assert _comment(store, "C", 1) == "[readonly, lock, spare] Motor"


def test_tag_apply_stages_a_changed_marker(workspace):
    store, ctx = workspace
    project = ctx.analysis.project_dir
    _edit_tags_py(project, 'bg="Green"', 'bg="Blue"')
    _edit_tags_py(project, 'bg="Red"', 'bg="Blue"')

    assert "2 tags changed" in dispatch(ctx, "tag apply")

    assert _comment(store, "DS", 20) == '<Cmd.Params bg="Blue"> [readonly] text'
    assert _comment(store, "DS", 10) == '<Recipe:block bg="Blue">'


def test_tag_apply_keeps_the_colour_of_a_block_that_tags_py_renames(workspace):
    store, ctx = workspace
    project = ctx.analysis.project_dir
    _edit_tags_py(project, ", comment_extra='bg=\"Red\"'", "")
    tags = project / "src" / "plc" / "tags.py"
    tags.write_text(
        tags.read_text(encoding="utf-8").replace('Block("Recipe"', 'Block("Batch"'),
        encoding="utf-8",
    )

    dispatch(ctx, "tag apply")

    assert _comment(store, "DS", 10) == '<Batch:block bg="Red">'
    assert _comment(store, "DS", 12) == "</Batch:block>"


def test_tag_apply_does_not_repeat_the_warning_about_a_flag(workspace, recwarn):
    _store, ctx = workspace

    dispatch(ctx, "tag apply")

    assert [str(w.message) for w in recwarn] == []


def test_a_retentive_address_starts_at_zero_in_the_simulation(tmp_path, monkeypatch):
    """pyrung starts a retentive address at 0, whatever its Initial Value, as pyrung 0.25.0 did.

    A CLICK does not apply the Initial Value of a retentive address at a download or at the STOP to
    RUN that ends it (runner round b44). Other cases are untested.
    """
    from pyrung import PLC

    with pytest.warns(UserWarning):
        program, _project = _build(tmp_path, monkeypatch, _address_rows())

    tags = PLC(program).step().tags

    assert tags["Speed_Kept"] == 0
    assert tags["Speed_Start"] == 7


def test_a_build_of_the_same_program_keeps_the_edits_in_tags_py(workspace, tmp_path, monkeypatch):
    """A build when ClickNick connects, or after a save that changed nothing, keeps the edit."""
    from clicknick.services.project_workspace import plc_backup_dir

    _store, ctx = workspace
    project = ctx.analysis.project_dir
    _edit_tags_py(project, "name='Motor',", "name='Motor', public=True,")
    edited = (project / "src" / "plc" / "tags.py").read_bytes()

    with pytest.warns(UserWarning):
        _build(tmp_path, monkeypatch, _address_rows())

    assert (project / "src" / "plc" / "tags.py").read_bytes() == edited
    assert not plc_backup_dir(project).exists()
    assert "1 tag changed" in dispatch(ctx, "tag apply")


def test_a_build_that_keeps_restored_edits_keeps_their_export(workspace, tmp_path, monkeypatch):
    """The kept src/plc names the export of an older build, so that export stays beside it."""
    from clicknick.services.project_workspace import export_matches_stamp, restore_plc_source

    store, ctx = workspace
    project = ctx.analysis.project_dir
    _edit_tags_py(project, "name='Motor',", "name='Motor', public=True,")
    pump = get_addr_key("C", 2)
    rows = _address_rows()
    rows[pump] = replace(rows[pump], comment="[readonly, spare] Pump two")
    # CLICK saves another nickname comment. The build backs up the edit and replaces it.
    with pytest.warns(UserWarning):
        _build(tmp_path, monkeypatch, rows)
    restore_plc_source(project)

    # ClickNick connects again. CLICK's program and nicknames are those of the last build.
    with pytest.warns(UserWarning):
        _build(tmp_path, monkeypatch, rows)

    assert "public=True" in (project / "src" / "plc" / "tags.py").read_text(encoding="utf-8")
    assert export_matches_stamp(project)
    assert "1 tag changed" in dispatch(ctx, "tag apply")
    assert _comment(store, "C", 1) == "[readonly, public, lock] Motor"


def test_a_restored_backup_keeps_the_parts_that_pyrung_does_not_read(
    workspace, tmp_path, monkeypatch
):
    from clicknick.services.project_workspace import restore_plc_source

    store, ctx = workspace
    project = ctx.analysis.project_dir
    _edit_tags_py(project, "name='Motor',", "name='Motor', public=True,")
    # Reload from CLICK backs up the edit and generates src/plc again.
    with pytest.warns(UserWarning):
        _build(tmp_path, monkeypatch, _address_rows(), replace_edits=True)
    assert "no changes" in dispatch(ctx, "tag apply")

    restore_plc_source(project)

    assert "1 tag changed" in dispatch(ctx, "tag apply")
    assert _comment(store, "C", 1) == "[readonly, public, lock] Motor"
    output = rung_commands._run_export(project)
    exported = CsvDataSource(str(output / "nicknames.csv")).load_all_addresses()
    assert exported[get_addr_key("C", 1)].comment == "[readonly, public, lock] Motor"
    assert exported[get_addr_key("C", 2)].comment == "[readonly, spare] Pump"
    assert exported[get_addr_key("DS", 10)].comment == '<Recipe:block bg="Red">'


#: The tags.py that pyrung 0.25.0, which ClickNick 0.30.0 ran, generates from ``_ROWS`` less
#: C2. pyrung 0.25.0 refused C2's flag. Made with pyrung 0.25.0's ladder_to_pyrung_project on
#: the csv folder of this file's workspace.
_TAGS_FROM_PYRUNG_0_25_0 = Path(__file__).parent / "fixtures" / "pyrung_0_25_0" / "tags.py.txt"


def _back_up_as_clicknick_0_30_0(project: Path) -> None:
    """Write the backup that ClickNick 0.30.0 made of this workspace's src/plc.

    It holds the tags.py of pyrung 0.25.0, with no stamp and no nicknames.pyrung.csv.
    """
    from clicknick.services.project_workspace import (
        EXPORT_STAMP_NAME,
        plc_backup_dir,
        plc_source_dir,
    )

    backup = plc_backup_dir(project)
    shutil.copytree(plc_source_dir(project), backup)
    (backup / EXPORT_STAMP_NAME).unlink()
    shutil.copyfile(_TAGS_FROM_PYRUNG_0_25_0, backup / "tags.py")


def test_a_restored_backup_from_clicknick_0_30_0_stages_no_tags(workspace):
    """pyrung 0.25.0 wrote no comments into tags.py and no nicknames.pyrung.csv.

    Diffed with this build's export, its tags.py would remove the text of the comments at
    C1, DS20, DS30 and DS31.
    """
    from clicknick.live.tag_commands import TAGS_NOT_STAGED, stage_tags_for_rung_apply
    from clicknick.services.project_workspace import (
        plc_source_dir,
        restore_plc_source,
    )

    store, ctx = workspace
    project = ctx.analysis.project_dir
    _back_up_as_clicknick_0_30_0(project)

    restore_plc_source(project)

    assert "name='Motor', readonly=True)" in (plc_source_dir(project) / "tags.py").read_text(
        encoding="utf-8"
    )
    assert not (project / "nicknames.pyrung.csv").exists()
    with pytest.raises(ValueError, match=re.escape(TAGS_NOT_STAGED)):
        dispatch(ctx, "tag apply")
    note = stage_tags_for_rung_apply(ctx, project)
    assert note.startswith(f"NOTE: {TAGS_NOT_STAGED}")
    assert store.get_dirty_keys() == set()


@pytest.mark.parametrize("backup", ["made by ClickNick 0.30.0", "of an earlier build"])
def test_a_restore_that_fails_after_the_swap_stages_no_tags(
    workspace, tmp_path, monkeypatch, backup
):
    """The swap puts the backup's code in src/plc. A later step puts the export back beside it.

    The export is this build's, so tag apply must refuse the code from the backup.
    """
    from clicknick.live.tag_commands import TAGS_NOT_STAGED, stage_tags_for_rung_apply
    from clicknick.services import project_workspace
    from clicknick.services.project_workspace import (
        export_matches_stamp,
        plc_source_dir,
        restore_plc_source,
    )

    store, ctx = workspace
    project = ctx.analysis.project_dir
    if backup == "made by ClickNick 0.30.0":
        _back_up_as_clicknick_0_30_0(project)
    else:
        _edit_tags_py(project, "name='Motor',", "name='Motor', public=True,")
        rows = _address_rows()
        rows[get_addr_key("C", 3)] = replace(rows[get_addr_key("C", 3)], comment="Blank lamp")
        # The build backs up the edit with its export, and writes another export
        with pytest.warns(UserWarning):
            _build(tmp_path, monkeypatch, rows)
    count = project_workspace._file_count

    def interrupted_count(root: Path) -> int:
        if root == plc_source_dir(project):
            raise KeyboardInterrupt
        return count(root)

    monkeypatch.setattr(project_workspace, "_file_count", interrupted_count)
    with pytest.raises(KeyboardInterrupt):
        restore_plc_source(project)
    monkeypatch.setattr(project_workspace, "_file_count", count)

    assert (project / "nicknames.pyrung.csv").is_file()
    assert not export_matches_stamp(project)
    with pytest.raises(ValueError, match=re.escape(TAGS_NOT_STAGED)):
        dispatch(ctx, "tag apply")
    assert stage_tags_for_rung_apply(ctx, project).startswith(f"NOTE: {TAGS_NOT_STAGED}")
    assert store.get_dirty_keys() == set()
