"""Tests for the ``tag apply`` live command.

``tag apply`` exports the code in ``src/plc`` and diffs it with ``nicknames.pyrung.csv``,
pyrung's export of the code as the build generated it. Only the edits survive the diff. It
stages them as one change and asks the GUI to open the Address Editor filtered to
"Changed". See ``_compute_tag_changes``.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from pyclickplc.addresses import get_addr_key

from clicknick.data.address_store import AddressStore
from clicknick.live import tag_commands
from clicknick.live.dispatch import DispatchContext, dispatch
from clicknick.live.tag_commands import _compute_tag_changes
from clicknick.services.project_workspace import write_export_stamp
from clicknick.utils import mdb_operations


class MockDataSource:
    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    file_path = "test.mdb"
    is_read_only = False
    is_database = True

    def load_all_addresses(self):
        return {}

    def save_changes(self, rows, changed_fields):
        return len(rows)


class MockAnalysis:
    is_available = True

    def __init__(self, project_dir):
        self.project_dir = project_dir


@pytest.fixture
def store():
    s = AddressStore(MockDataSource())
    s.load_initial_data()
    return s


def _row(store, mem, addr):
    return store.get_visible_row(get_addr_key(mem, addr))


# --- pure diff core --------------------------------------------------------


def test_no_edits_yields_no_changes(store):
    # Baseline and current exports identical -> nothing to apply.
    base = {get_addr_key("DS", 1): _row(store, "DS", 1)}
    assert _compute_tag_changes(base, dict(base), store) == []


def test_rename_detected(store):
    key = get_addr_key("DS", 1)
    base = {key: _row(store, "DS", 1)}
    cur = {key: replace(base[key], nickname="Setpoint")}
    assert _compute_tag_changes(base, cur, store) == [(key, "nickname", "Setpoint")]


def test_new_tag_on_empty_slot_counts_only_set_fields(store):
    # Address absent from baseline (a brand-new nickname) -> compared to default.
    key = get_addr_key("DS", 2)
    cur_row = replace(_row(store, "DS", 2), nickname="NewTag", initial_value="0")
    changes = _compute_tag_changes({}, {key: cur_row}, store)
    # nickname is set; initial_value "0" is the numeric default -> not a change.
    assert changes == [(key, "nickname", "NewTag")]


def test_initial_value_default_normalization(store):
    # base "" vs current "0" on a numeric are both default -> not a change.
    key = get_addr_key("DS", 1)
    base = {key: replace(_row(store, "DS", 1), initial_value="")}
    cur = {key: replace(_row(store, "DS", 1), initial_value="0")}
    assert _compute_tag_changes(base, cur, store) == []


def test_initial_value_real_change_detected(store):
    key = get_addr_key("DS", 1)
    base = {key: replace(_row(store, "DS", 1), initial_value="0")}
    cur = {key: replace(_row(store, "DS", 1), initial_value="5")}
    assert _compute_tag_changes(base, cur, store) == [(key, "initial_value", "5")]


def test_comment_and_retentive_changes_detected(store):
    key = get_addr_key("DS", 1)
    base = {key: _row(store, "DS", 1)}
    cur = {key: replace(base[key], comment="[uom=degF]", retentive=not base[key].retentive)}
    changes = _compute_tag_changes(base, cur, store)
    assert (key, "comment", "[uom=degF]") in changes
    assert (key, "retentive", not base[key].retentive) in changes


def test_address_not_in_store_is_skipped(store):
    # A row the store does not track (bogus key) must not crash or apply.
    bogus = 10_000_000
    fake = replace(_row(store, "DS", 1), nickname="X")
    assert _compute_tag_changes({}, {bogus: fake}, store) == []


# --- dispatch integration (export step monkeypatched) ----------------------


def _patch_exports(monkeypatch, base, cur):
    monkeypatch.setattr(tag_commands, "_load_export_rows", lambda _project_dir: (base, cur))


def test_tag_apply_applies_and_opens_changed(store, tmp_path, monkeypatch):
    key = get_addr_key("DS", 1)
    base = {key: _row(store, "DS", 1)}
    cur = {key: replace(base[key], nickname="Setpoint", comment="target")}
    _patch_exports(monkeypatch, base, cur)

    opened: list[str] = []
    ctx = DispatchContext(
        store=store, analysis=MockAnalysis(tmp_path), show_address_editor=opened.append
    )
    result = dispatch(ctx, "tag apply")

    assert "1 tag changed" in result
    assert opened == ["changed"]
    row = store.get_visible_row(key)
    assert row.nickname == "Setpoint"
    assert row.comment == "target"
    assert store.is_dirty(key)


def test_tag_apply_batches_single_undo_frame(store, tmp_path, monkeypatch):
    k1, k2 = get_addr_key("DS", 1), get_addr_key("DS", 2)
    base = {k1: _row(store, "DS", 1), k2: _row(store, "DS", 2)}
    cur = {k1: replace(base[k1], nickname="A"), k2: replace(base[k2], nickname="B")}
    _patch_exports(monkeypatch, base, cur)

    ctx = DispatchContext(store=store, analysis=MockAnalysis(tmp_path))
    assert "2 tags changed" in dispatch(ctx, "tag apply")

    store.undo()  # one frame reverts both
    assert not store.is_dirty(k1)
    assert not store.is_dirty(k2)


def test_tag_apply_no_changes_leaves_editor_closed(store, tmp_path, monkeypatch):
    base = {get_addr_key("DS", 1): _row(store, "DS", 1)}
    _patch_exports(monkeypatch, base, dict(base))

    opened: list[str] = []
    ctx = DispatchContext(
        store=store, analysis=MockAnalysis(tmp_path), show_address_editor=opened.append
    )
    assert "no changes" in dispatch(ctx, "tag apply")
    assert opened == []


def test_unstaged_tags_note_names_the_tags_until_tag_apply_stages_them(
    store, tmp_path, monkeypatch
):
    k1, k2 = get_addr_key("C", 4), get_addr_key("Y", 4)
    base = {k1: _row(store, "C", 4), k2: _row(store, "Y", 4)}
    cur = {k1: replace(base[k1], nickname="JamFault"), k2: replace(base[k2], nickname="JamLight")}
    _patch_exports(monkeypatch, base, cur)
    ctx = DispatchContext(store=store, analysis=MockAnalysis(tmp_path))

    note = tag_commands.unstaged_tags_note(ctx, tmp_path)
    assert note.startswith("NOTE: src/plc/tags.py changes 2 tags that are not staged")
    assert "C4" in note and "Y004" in note
    assert note.endswith("rung apply and tag apply stage them.")

    dispatch(ctx, "tag apply")
    assert tag_commands.unstaged_tags_note(ctx, tmp_path) == ""


def test_rung_apply_stages_the_tags_that_are_not_staged_yet(store, tmp_path, monkeypatch):
    k1, k2 = get_addr_key("C", 4), get_addr_key("Y", 4)
    base = {k1: _row(store, "C", 4), k2: _row(store, "Y", 4)}
    cur = {k1: replace(base[k1], nickname="JamFault"), k2: replace(base[k2], nickname="JamLight")}
    _patch_exports(monkeypatch, base, cur)
    opened: list[str] = []
    ctx = DispatchContext(
        store=store, analysis=MockAnalysis(tmp_path), show_address_editor=opened.append
    )

    line = tag_commands.stage_tags_for_rung_apply(ctx, tmp_path)

    assert line == "Staged 2 tags from src/plc/tags.py (C4, Y004)."
    assert store.get_visible_row(k1).nickname == "JamFault"
    assert store.get_visible_row(k2).nickname == "JamLight"
    assert opened == []
    # A second rung apply finds nothing left to stage
    assert tag_commands.stage_tags_for_rung_apply(ctx, tmp_path) == ""


def test_staged_tags_show_in_review_changes_when_it_opens(store, tmp_path):
    opened: list[str] = []
    ctx = DispatchContext(
        store=store,
        analysis=MockAnalysis(tmp_path),
        show_address_editor=opened.append,
        show_proposal=lambda *_args: None,
    )

    where = tag_commands.show_staged_tags(ctx, in_review_changes=True)

    assert where == "Review Changes shows them under Tags. Sync them there."
    assert opened == []


def test_staged_tags_open_the_address_editor_when_review_changes_does_not(store, tmp_path):
    opened: list[str] = []
    ctx = DispatchContext(
        store=store,
        analysis=MockAnalysis(tmp_path),
        show_address_editor=opened.append,
        show_proposal=lambda *_args: None,
    )

    where = tag_commands.show_staged_tags(ctx, in_review_changes=False)

    assert where.startswith("Review them in the Address Editor under Changed")
    assert opened == ["changed"]


def test_rung_apply_stages_no_tags_when_tags_py_cannot_be_read(store, tmp_path, monkeypatch):
    def fail(_project_dir):
        raise ValueError("tags.py did not define `mapping`")

    monkeypatch.setattr(tag_commands, "_load_export_rows", fail)
    ctx = DispatchContext(store=store, analysis=MockAnalysis(tmp_path))
    line = tag_commands.stage_tags_for_rung_apply(ctx, tmp_path)
    assert line.startswith(f"NOTE: {tag_commands.TAGS_NOT_STAGED} It could not read the file.")


def test_unstaged_tags_note_says_nothing_when_tags_py_cannot_be_read(store, tmp_path, monkeypatch):
    def fail(_project_dir):
        raise ValueError("tags.py did not define `mapping`")

    monkeypatch.setattr(tag_commands, "_load_export_rows", fail)
    ctx = DispatchContext(store=store, analysis=MockAnalysis(tmp_path))
    assert tag_commands.unstaged_tags_note(ctx, tmp_path) == ""


def test_tag_apply_requires_project(store):
    # No analysis -> no persisted project dir -> clear error, not a crash.
    with pytest.raises(ValueError, match="There is no workspace. Connect to a CLICK window first."):
        dispatch(DispatchContext(store=store), "tag apply")


_EMPTY_TAGS = (
    "from pyrung.click import ClickBlocks, TagMap\n"
    "blocks = ClickBlocks()\n"
    "mapping = TagMap([], include_system=False)\n"
)
_MOTOR = 'blocks.c.slot(1, name="Motor")\n'


def _plc_workspace(tmp_path, *, tags: str, system_tags: str | None = None, baseline: bool = True):
    plc = tmp_path / "src" / "plc"
    plc.mkdir(parents=True)
    (plc / "__init__.py").write_text("", encoding="utf-8")
    (plc / "tags.py").write_text(tags, encoding="utf-8")
    if system_tags is not None:
        (plc / "system_tags.py").write_text(system_tags, encoding="utf-8")
    if baseline:
        tag_commands._export_tags(plc, tmp_path / "nicknames.pyrung.csv")
        write_export_stamp(tmp_path)


def test_load_export_rows_diffs_the_code_with_the_builds_export(tmp_path):
    _plc_workspace(tmp_path, tags=_EMPTY_TAGS + _MOTOR)
    tags = tmp_path / "src" / "plc" / "tags.py"
    tags.write_text(tags.read_text(encoding="utf-8").replace("Motor", "Pump"), encoding="utf-8")

    base, cur = tag_commands._load_export_rows(tmp_path)

    key = get_addr_key("C", 1)
    assert (base[key].nickname, cur[key].nickname) == ("Motor", "Pump")


def test_load_export_rows_reads_system_tags_py(tmp_path):
    system_tags = "from .tags import blocks\nblocks.sc.slot(50, comment='First scan')\n"
    _plc_workspace(tmp_path, tags=_EMPTY_TAGS, system_tags=system_tags)
    path = tmp_path / "src" / "plc" / "system_tags.py"
    path.write_text(system_tags.replace("First scan", "Startup"), encoding="utf-8")

    base, cur = tag_commands._load_export_rows(tmp_path)

    key = get_addr_key("SC", 50)
    assert (base[key].comment, cur[key].comment) == ("First scan", "Startup")


def test_load_export_rows_refuses_code_with_no_baseline(tmp_path):
    _plc_workspace(tmp_path, tags=_EMPTY_TAGS, baseline=False)

    with pytest.raises(tag_commands.NoTagBaselineError) as caught:
        tag_commands._load_export_rows(tmp_path)

    message = str(caught.value)
    assert message.startswith(tag_commands.TAGS_NOT_STAGED)
    assert "nicknames.pyrung.csv" in message
    assert "Reload from CLICK" in message


def test_rung_apply_says_why_it_stages_no_tags_without_a_baseline(store, tmp_path):
    _plc_workspace(tmp_path, tags=_EMPTY_TAGS + _MOTOR, baseline=False)
    ctx = DispatchContext(store=store, analysis=MockAnalysis(tmp_path))

    line = tag_commands.stage_tags_for_rung_apply(ctx, tmp_path)

    assert line.startswith(f"NOTE: {tag_commands.TAGS_NOT_STAGED} The workspace has no")
    assert store.get_dirty_keys() == set()


# --- a real workspace generated from CLICK's nicknames -----------------------


class RowsDataSource(MockDataSource):
    def __init__(self, rows):
        self.rows = rows

    def load_all_addresses(self):
        return dict(self.rows)


def _generated_workspace(tmp_path, monkeypatch, rows, *, project_ini: str | None = None):
    """Generate a workspace from *rows* the way a CLICK save does; return (store, ctx)."""
    from pyrung import Program, copy, rung
    from pyrung.click import ClickBlocks, TagMap, pyrung_to_ladder

    from clicknick.services import analysis_service

    blocks = ClickBlocks()
    with Program() as program:
        with rung():
            copy(blocks.ds[1], blocks.ds[10])
            copy(blocks.df[1], blocks.df[10])
    bundle = pyrung_to_ladder(program, TagMap([], include_system=False))
    monkeypatch.setattr(
        "clicknick.ladder.program.program_save",
        lambda _source, destination, *, index: bundle.write(destination),
    )
    monkeypatch.setattr(analysis_service, "_read_nickname_rows", lambda _db: rows)
    click_folder = tmp_path / "click"
    click_folder.mkdir()
    if project_ini is not None:
        (click_folder / "Project.ini").write_text(project_ini, encoding="utf-8")
    _dataview, _program, project, _tag_maps = analysis_service._build_graph(
        click_folder, click_folder / "SC_.mdb", tmp_path / "workspace"
    )
    store = AddressStore(RowsDataSource(rows))
    store.load_initial_data()
    return store, DispatchContext(store=store, analysis=MockAnalysis(project))


def _edit_tags_py(ctx, old: str, new: str) -> None:
    tags = ctx.analysis.project_dir / "src" / "plc" / "tags.py"
    text = tags.read_text(encoding="utf-8")
    assert text.count(old) == 1, text
    tags.write_text(text.replace(old, new), encoding="utf-8")


def _rows(**comments):
    from pyclickplc.banks import DataType

    from clicknick.models.address_row import AddressRow

    names = {
        "DS1": ("Tank_Level", DataType.INT),
        "DS2": ("Tank_Temp", DataType.INT),
        "DS3": ("Tank_Out", DataType.INT),
        "DS10": ("Level_Copy", DataType.INT),
        "DF1": ("Level_In", DataType.FLOAT),
        "DF10": ("Level_Scaled", DataType.FLOAT),
    }
    rows = {}
    for display, (nickname, data_type) in names.items():
        mem, addr = display.rstrip("0123456789"), int(display.lstrip("DSF"))
        rows[get_addr_key(mem, addr)] = AddressRow(
            mem, addr, nickname=nickname, comment=comments.get(display, ""), data_type=data_type
        )
    return rows


def test_tag_apply_keeps_the_comment_text_and_block_tag_tags_py_leaves_out(tmp_path, monkeypatch):
    rows = _rows(DS1="<Tank> Level in tank 3", DS2="[uom=degC] temp", DS3="</Tank>")
    store, ctx = _generated_workspace(tmp_path, monkeypatch, rows)
    _edit_tags_py(ctx, "name='Tank_Level'", "name='Tank_Level', uom='mm'")
    _edit_tags_py(ctx, "uom='degC'", "uom='degF'")

    assert "2 tags changed" in dispatch(ctx, "tag apply")

    assert _row(store, "DS", 1).comment == "<Tank> [uom=mm] Level in tank 3"
    assert _row(store, "DS", 2).comment == "[uom=degF] temp"
    assert store.get_dirty_keys() == {get_addr_key("DS", 1), get_addr_key("DS", 2)}


_ANALOG_INPUT_DF1 = "[SystemConfig]\nItem1=192\n[CPUBuild]\nAD1=DF1,10,0\nDA1=DF5,10,0\n"


def test_tag_apply_on_an_unedited_workspace_leaves_analog_inputs_alone(tmp_path, monkeypatch):
    """The analog inputs come from the workspace, not from a CLICK folder at apply time."""
    rows = _rows(DF1="Level in")
    store, ctx = _generated_workspace(tmp_path, monkeypatch, rows, project_ini=_ANALOG_INPUT_DF1)

    assert "no changes" in dispatch(ctx, "tag apply")

    _edit_tags_py(ctx, "name='Level_Scaled'", "name='Level_Scaled', uom='mm'")
    assert "1 tag changed" in dispatch(ctx, "tag apply")
    assert store.get_dirty_keys() == {get_addr_key("DF", 10)}
    assert _row(store, "DF", 1).comment == "Level in"


def test_tag_apply_uses_the_analog_inputs_the_workspace_was_generated_with(tmp_path, monkeypatch):
    rows = _rows(DF1="Level in")
    store, ctx = _generated_workspace(tmp_path, monkeypatch, rows, project_ini=_ANALOG_INPUT_DF1)

    # CLICK's hardware settings change after the save the workspace came from.
    (tmp_path / "click" / "Project.ini").unlink()

    assert "no changes" in dispatch(ctx, "tag apply")
    assert store.get_dirty_keys() == set()


def test_tag_apply_refuses_a_workspace_with_no_baseline(tmp_path, monkeypatch):
    rows = _rows(DF1="Level in")
    store, ctx = _generated_workspace(tmp_path, monkeypatch, rows, project_ini=_ANALOG_INPUT_DF1)
    _edit_tags_py(ctx, "name='Level_Scaled'", "name='Level_Scaled', uom='mm'")
    (ctx.analysis.project_dir / "nicknames.pyrung.csv").unlink()

    with pytest.raises(ValueError, match="Workspace > Reload from CLICK"):
        dispatch(ctx, "tag apply")
    assert store.get_dirty_keys() == set()


def test_tag_apply_keeps_annotations_tags_py_did_not_change(store):
    # The store's comment gained [readonly] after the workspace was generated.
    key = get_addr_key("DS", 1)
    with store.edit_session("user") as session:
        session.set_field(key, "comment", "[readonly] Setpoint")
    base = {key: replace(_row(store, "DS", 1), comment="")}
    cur = {key: replace(base[key], comment="[uom=mm]")}

    changes = _compute_tag_changes(base, cur, store)

    assert changes == [(key, "comment", "[readonly, uom=mm] Setpoint")]


def test_tag_apply_refuses_annotations_that_clash_with_the_comment(store):
    key = get_addr_key("DS", 1)
    with store.edit_session("user") as session:
        session.set_field(key, "comment", "[choices=Off:0|On:1] Mode")
    base = {key: replace(_row(store, "DS", 1), comment="")}
    cur = {key: replace(base[key], comment="[min=0, max=10]")}

    with pytest.raises(ValueError, match="DS1"):
        _compute_tag_changes(base, cur, store)


def test_a_missing_tags_py_says_how_to_write_it_again(tmp_path) -> None:
    _plc_workspace(tmp_path, tags=_EMPTY_TAGS)
    (tmp_path / "src" / "plc" / "tags.py").unlink()
    with pytest.raises(ValueError, match=r"holds no tags.py. Use Workspace > Reload from CLICK"):
        tag_commands._export_tags(tmp_path / "src" / "plc", tmp_path / "out.csv")


def test_a_character_click_cannot_hold_says_where_to_change_it(tmp_path) -> None:
    """Run pyrung's own ``to_nickname_file``, which pyclickplc's ``write_csv`` refuses."""
    arrow = 'blocks.c.slot(1, name="Motor", comment="a\\u2192b")\n'
    _plc_workspace(tmp_path, tags=_EMPTY_TAGS + arrow, baseline=False)
    with pytest.raises(ValueError, match=r"C1.*→.*Change it in src/plc/tags.py"):
        tag_commands._export_tags(tmp_path / "src" / "plc", tmp_path / "out.csv")
