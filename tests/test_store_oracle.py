"""Test that the store's kept derived state equals a full rebuild.

AddressStore keeps visible rows, validation, dirty markers, the nickname index,
the loaded-with-error mask and block colors up to date incrementally. The test runs
random sequences of edits, undo, redo, discard, Sync and external CLICK writes against
a store. After every step it rebuilds a second store from the same inputs (database
rows and the user's overrides) and compares every derived fact. It also checks each
edit against the cascade rules. The rows the caller set hold what was set. Other rows
change only in their block tag, and only when the block tag of an edited row changed.
"""

from __future__ import annotations

import random
from dataclasses import replace
from types import MappingProxyType

import pytest
from pyclickplc.addresses import get_addr_key, parse_addr_key
from pyclickplc.banks import INTERLEAVED_PAIRS, DataType
from pyclickplc.blocks import parse_block_tag

from clicknick.data.address_store import AddressStore
from clicknick.models.address_row import AddressRow, initial_values_differ
from clicknick.models.validation import trim_entry, validate_comment
from clicknick.services.block_service import (
    compute_block_colors,
    remove_block_tag,
    same_block_tag,
)
from clicknick.utils import mdb_operations
from clicknick.views.address_editor.view_builder import build_unified_view

CONTENT_FIELDS = ("nickname", "comment", "initial_value", "retentive")
VALIDATION_FIELDS = (
    "is_valid",
    "_nickname_valid",
    "nickname_error",
    "comment_valid",
    "comment_error",
    "initial_value_valid",
    "initial_value_error",
    "initial_value_warning",
    "loaded_with_error",
)

# The pools are small, so duplicates collide often. That includes case-only duplicates,
# block tags and pair tags.
# A value with a space at either end is stored trimmed when set. If CLICK's database holds
# such a value, a staged edit trims it.
# On a TXT row, the initial value "€" gets a warning while Retentive is off, and "\r" gets an
# error.
KEYS = (
    [get_addr_key("C", n) for n in range(1, 9)]
    + [get_addr_key("DS", n) for n in (1, 2)]
    + [get_addr_key(mem, n) for mem in ("T", "TD") for n in range(1, 5)]
    + [get_addr_key(mem, n) for mem in ("CT", "CTD") for n in (1, 2)]
    + [get_addr_key(mem, n) for mem in ("X", "SC", "SD") for n in (1, 2)]
    + [get_addr_key("TXT", n) for n in (1, 2)]
)
NICKNAMES = [
    "",
    "Alpha",
    "alpha",
    "Alpha ",
    "Beta",
    " Beta",
    "Gamma",
    "Pump_1",
    "log",
    "_IO1_Module_Error",
]
COMMENTS = [
    "",
    "note",
    " note",
    "note ",
    "  ",
    "<Blk>\nnote",
    "note\r\n</Blk>",
    " <Blk>\nnote",
    "<Blk> ",
    "<Blk>",
    "</Blk>",
    "<Blk />",
    "<Other bg='Red'>",
    "</Other>",
    "<Tm> delay",
    "</Tm>",
    "preset <Tm_D>",
    "preset <Tm_D> ",
    "</Tm_D>",
    "<Tm bg='Blue'>",
    "<Cnt_D /> count",
]
INITIAL_VALUES = ["", "0", "5", "€", "\r"]
FIELD_VALUES = {
    "nickname": NICKNAMES,
    "comment": COMMENTS,
    "initial_value": INITIAL_VALUES,
    "retentive": [True, False],
}


def _row(addr_key: int, **fields) -> AddressRow:
    memory_type, address = parse_addr_key(addr_key)
    return AddressRow(memory_type=memory_type, address=address, **fields)


class Source:
    """Data source that both the test (acting as CLICK) and Sync write rows to."""

    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    file_path = "oracle.mdb"
    is_read_only = False
    is_database = True

    def __init__(self, rows: dict[int, AddressRow]) -> None:
        self.rows = rows

    def load_all_addresses(self) -> dict[int, AddressRow]:
        return dict(self.rows)

    def save_changes(self, rows, changed_fields) -> int:
        for row in rows:
            stored = mdb_operations.stored_row(row)
            held = self.rows.get(row.addr_key)
            if held is None:
                # The database keeps content, used and data type only, as SC_.mdb does.
                self.rows[row.addr_key] = _row(
                    row.addr_key,
                    **{name: getattr(stored, name) for name in CONTENT_FIELDS},
                    used=row.used,
                    data_type=row.data_type,
                )
            else:
                # An update writes only the changed fields, as save_changes does in SC_.mdb.
                self.rows[row.addr_key] = _updated(held, stored, changed_fields)
        return len(rows)


def _updated(held: AddressRow, stored: AddressRow, changed_fields) -> AddressRow:
    """Return *held* with the fields of *stored* that *changed_fields* names for it."""
    names = changed_fields.get(stored.addr_key, ())
    return replace(held, **{name: getattr(stored, name) for name in names})


def _differs(row: AddressRow, base: AddressRow, name: str) -> bool:
    if name == "initial_value":
        return initial_values_differ(row, base)
    return getattr(row, name) != getattr(base, name)


def _rebuild(store: AddressStore, source: Source) -> AddressStore:
    """Return a store derived from scratch from the same inputs."""
    fresh = AddressStore(Source(dict(source.rows)))
    fresh.load_initial_data()
    # Input is what the user intends: the fields they set and the values. This code derives
    # which of those still differ from the database, without the store's own helpers.
    overrides = {}
    for key, values in store.user_overrides.items():
        base = fresh.base_state[key]
        kept = {
            name: value
            for name, value in values.items()
            if _differs(replace(base, **{name: value}), base, name)
        }
        if kept:
            overrides[key] = MappingProxyType(kept)
    fresh.user_overrides = overrides
    fresh._recompute_visible(set(fresh.visible_state))
    fresh._rebuild_nickname_index()
    fresh._validate_all_rows()
    return fresh


def _assert_matches_rebuild(store: AddressStore, source: Source, step: str) -> None:
    fresh = _rebuild(store, source)

    # Overrides hold values only, and only values the database does not already hold.
    assert store.user_overrides == fresh.user_overrides, (step, "overrides")

    for key in KEYS:
        kept, expected = store.visible_state[key], fresh.visible_state[key]
        for name in CONTENT_FIELDS + VALIDATION_FIELDS:
            assert getattr(kept, name) == getattr(expected, name), (step, key, name)
        assert kept.has_reportable_error == expected.has_reportable_error, (step, key)
        assert store.is_dirty(key) == fresh.is_dirty(key), (step, key, "is_dirty")
        for name in CONTENT_FIELDS:
            assert store.is_field_dirty(key, name) == fresh.is_field_dirty(key, name), (
                step,
                key,
                f"dirty {name}",
            )
        if kept.nickname:
            assert store.is_duplicate_nickname(kept.nickname, key) == fresh.is_duplicate_nickname(
                kept.nickname, key
            ), (step, key, "duplicate index")
        # The database is the base layer: it must match what CLICK holds.
        for name in CONTENT_FIELDS + ("loaded_with_error",):
            assert getattr(store.base_state[key], name) == getattr(fresh.base_state[key], name), (
                step,
                key,
                f"base {name}",
            )

    assert store.has_errors() == fresh.has_errors(), step
    assert store.has_unsaved_changes() == fresh.has_unsaved_changes(), step

    # Block colors along the unified view's row order, recomputed from scratch.
    view = store.get_unified_view()
    rows = [fresh.visible_state[row.addr_key] for row in view.rows]
    expected_colors = {
        rows[idx].addr_key: color for idx, color in compute_block_colors(rows).items()
    }
    assert store.block_colors == expected_colors, step


def _assert_cascade_rules(
    before: dict[int, AddressRow],
    store: AddressStore,
    caller_set: dict[tuple[int, str], object],
    step: str,
) -> None:
    """Check that the rows the caller set hold what was set, as stored (trim_entry).

    Other rows change only as cascades may."""
    for (key, name), value in caller_set.items():
        assert not _differs(
            replace(before[key], **{name: trim_entry(name, value, before[key].data_type)}),
            store.visible_state[key],
            name,
        ), (
            step,
            key,
            name,
            "caller's value",
        )

    tag_changed = any(
        not same_block_tag(parse_block_tag(before[key].comment), parse_block_tag(value))
        for (key, name), value in caller_set.items()
        if name == "comment"
    )
    retentive_pairs = {
        get_addr_key(INTERLEAVED_PAIRS[before[key].memory_type], before[key].address)
        for (key, name) in caller_set
        if name == "retentive" and before[key].memory_type in INTERLEAVED_PAIRS
    }
    for key, old in before.items():
        new = store.visible_state[key]
        for name in ("nickname", "initial_value"):
            if (key, name) not in caller_set:
                assert getattr(new, name) == getattr(old, name), (step, key, name, "cascaded")
        if (key, "retentive") not in caller_set and key not in retentive_pairs:
            assert new.retentive == old.retentive, (step, key, "retentive cascaded")
        if (key, "comment") not in caller_set and new.comment != old.comment:
            assert tag_changed, (step, key, "comment changed by a free-text edit")
            # A cascade may only add, rename or remove the block tag in a comment. The rest of
            # the comment stays the same, the spaces at its ends included. remove_block_tag
            # takes only the one space that add_block_tag puts before a tag. So the text
            # without the tag is the same on both sides, space for space.
            assert remove_block_tag(new.comment) == remove_block_tag(old.comment), (
                step,
                key,
                old.comment,
                new.comment,
            )
            # A cascade never turns a valid comment invalid.
            if validate_comment(old.comment)[0]:
                assert validate_comment(new.comment)[0], (step, key, old.comment, new.comment)


def _tied_keys(store: AddressStore, key: int) -> list[int]:
    """Return the rows a cascade from *key* may write.

    These are its T/TD (CT/CTD) pair and the rows of its memory type that hold a tag of
    the same block. Its open/close match is among them."""
    row = store.visible_state[key]
    tied = []
    if row.memory_type in INTERLEAVED_PAIRS:
        tied.append(get_addr_key(INTERLEAVED_PAIRS[row.memory_type], row.address))
    name = parse_block_tag(row.comment).name
    if name is not None:
        tied += [
            other
            for other in KEYS
            if other != key
            and store.visible_state[other].memory_type == row.memory_type
            and parse_block_tag(store.visible_state[other].comment).name == name
        ]
    return tied


def _random_edit(rng: random.Random, store: AddressStore) -> str:
    edits = []
    caller_set: dict[tuple[int, str], object] = {}
    before = {key: store.visible_state[key] for key in KEYS}

    def set_field(session, key: int, name: str, value) -> None:
        session.set_field(key, name, value)
        caller_set[(key, name)] = value
        edits.append(f"{key}.{name}={value!r}")

    with store.edit_session("random edit") as session:
        for _ in range(rng.randint(1, 3)):
            key = rng.choice(KEYS)
            name = rng.choice(
                (
                    "nickname",
                    "nickname",
                    "comment",
                    "comment",
                    "comment",
                    "initial_value",
                    "retentive",
                )
            )
            set_field(session, key, name, rng.choice(FIELD_VALUES[name]))
            tied = _tied_keys(store, key)
            if name in ("comment", "retentive") and tied and rng.random() < 0.5:
                # The same edit sets a row a cascade from this one would write
                # (paste over both rows, Discard row changes on both).
                set_field(session, rng.choice(tied), name, rng.choice(FIELD_VALUES[name]))
    step = "edit " + ", ".join(edits)
    _assert_cascade_rules(before, store, caller_set, step)
    return step


def _fix_errors(store: AddressStore) -> str | None:
    """Put each row in error back as the database has it, or empty it if the
    database's row is in error too. A user does this before Sync. Return the step."""
    fixed: set[int] = set()
    for _ in range(3):
        in_error = [key for key in KEYS if store.visible_state[key].has_reportable_error]
        if not in_error:
            break
        caller_set: dict[tuple[int, str], object] = {}
        before = {key: store.visible_state[key] for key in KEYS}
        with store.edit_session("fix errors") as session:
            for key in in_error:
                base = store.base_state[key]
                fixes = {"nickname": base.nickname, "comment": base.comment}
                if not store.is_dirty(key):
                    fixes = {"nickname": "", "comment": ""}
                for name, value in fixes.items():
                    session.set_field(key, name, value)
                    caller_set[(key, name)] = value
        fixed.update(in_error)
        _assert_cascade_rules(before, store, caller_set, f"fix errors on {in_error}")
    return f"fix errors on {sorted(fixed)}" if fixed else None


def _random_click_change(
    rng: random.Random, store: AddressStore, source: Source, *, beside_edits: bool = False
) -> tuple[int, str, str]:
    """Make CLICK write one field.

    With *beside_edits*, the field is mostly one that the user did not set on a row they
    edited. Sync must not put that field back."""
    beside = [
        (key, name)
        for key, values in store.user_overrides.items()
        for name in ("nickname", "comment")
        if name not in values
    ]
    if beside_edits and beside and rng.random() < 0.8:
        key, name = rng.choice(sorted(beside))
        # Comments mostly: a new nickname often collides and Sync refuses.
        if name == "nickname" and rng.random() < 0.5:
            value = rng.choice(NICKNAMES)
        else:
            value = rng.choice(["changed in CLICK", "note", ""])
        current = source.rows.get(key) or _row(key)
        source.rows[key] = replace(current, **{name: value})
        return key, name, value

    pending = [
        (key, name)
        for key, values in store.user_overrides.items()
        for name in values
        if name in ("nickname", "comment")
    ]
    if pending and rng.random() < 0.5:
        # CLICK saves exactly what the user has pending (typed in both places).
        key, name = rng.choice(sorted(pending))
        value = store.user_overrides[key][name]
    else:
        key = rng.choice(KEYS)
        name = rng.choice(("nickname", "comment"))
        value = rng.choice(NICKNAMES if name == "nickname" else COMMENTS)
    current = source.rows.get(key) or _row(key)
    source.rows[key] = replace(current, **{name: value})
    return key, name, value


def _save(store: AddressStore) -> bool:
    """Run Sync and return True if it wrote.

    Every caller is refused while there are validation errors. Sync reads the database
    first, so whether it has errors is known only after that read.
    """
    had_edits = store.has_unsaved_changes()
    try:
        store.save_all_changes()
    except RuntimeError as exc:
        assert "validation errors" in str(exc)
        assert store.has_errors()
        assert store.has_unsaved_changes()
        return False
    assert not store.has_unsaved_changes()
    return had_edits


@pytest.mark.parametrize("seed", range(12))
def test_incremental_state_matches_full_rebuild(seed: int) -> None:
    rng = random.Random(seed)
    t = {n: get_addr_key("T", n) for n in (1, 3)}
    td = {n: get_addr_key("TD", n) for n in (1, 3)}
    txt = {n: get_addr_key("TXT", n) for n in (1, 2)}
    source = Source(
        {
            KEYS[0]: _row(KEYS[0], nickname="Alpha", comment="<Blk>"),
            KEYS[3]: _row(KEYS[3], nickname="Beta", comment="</Blk>"),
            t[1]: _row(t[1], comment="<Tm> delay"),
            t[3]: _row(t[3], comment="</Tm>"),
            td[1]: _row(td[1], comment="preset <Tm_D>"),
            td[3]: _row(td[3], comment="</Tm_D>"),
            # System nicknames CLICK writes and ClickNick would refuse from the user.
            get_addr_key("SC", 1): _row(get_addr_key("SC", 1), nickname="log"),
            get_addr_key("X", 1): _row(get_addr_key("X", 1), nickname="_IO1_Module_Error"),
            get_addr_key("SD", 1): _row(get_addr_key("SD", 1), nickname="_Fixed_Scan_Time(ms)"),
            # TXT rows with Retentive off, so that "€" gets a warning. TXT2 loads with one.
            txt[1]: _row(txt[1], data_type=DataType.TXT, retentive=False),
            txt[2]: _row(txt[2], data_type=DataType.TXT, retentive=False, initial_value="€"),
        }
    )
    store = AddressStore(source)
    store.load_initial_data()
    store.set_unified_view(build_unified_view(store.visible_state))
    _assert_matches_rebuild(store, source, "load")

    history = []
    for _ in range(30):
        op = rng.choice(
            ("edit", "edit", "edit", "undo", "redo", "save", "click", "click", "stale", "discard")
        )
        if op == "edit":
            step = _random_edit(rng, store)
        elif op == "undo":
            store.undo()
            step = "undo"
        elif op == "redo":
            store.redo()
            step = "redo"
        elif op == "save":
            _save(store)
            step = "save"
        elif op == "click":
            key, name, value = _random_click_change(rng, store, source)
            store._on_database_update()
            step = f"CLICK writes {key}.{name}={value!r}"
        elif op == "stale":
            # CLICK writes between two polls and the user syncs before the next one.
            if fixed := _fix_errors(store):
                history.append(fixed)
                _assert_matches_rebuild(store, source, " -> ".join(history))
            key, name, value = _random_click_change(rng, store, source, beside_edits=True)
            user_has_field = name in store.user_overrides.get(key, {})
            wrote = _save(store)
            if not user_has_field:
                # A Sync that writes reads the database first. That read stages the trim of a
                # value with an edge space, and Sync writes the trim too.
                written = trim_entry(name, value, source.rows[key].data_type) if wrote else value
                assert getattr(source.rows[key], name) == written, (key, name, "overwritten")
            store._on_database_update()  # the next poll
            step = f"CLICK writes {key}.{name}={value!r} unpolled, then save"
        else:
            store.discard_all_changes()
            step = "discard"
        history.append(step)
        _assert_matches_rebuild(store, source, " -> ".join(history))


class _MdbFake(Source):
    """SC_.mdb as save_changes leaves it.

    A deleted row is gone, and an inserted row is stored_row. An updated row holds the
    changed fields of stored_row and keeps its other fields.
    """

    def save_changes(self, rows, changed_fields) -> int:
        for row in rows:
            stored = mdb_operations.stored_row(row)
            held = self.rows.get(row.addr_key)
            if row.needs_full_delete(is_dirty=True):
                self.rows.pop(row.addr_key, None)
            elif held is None:
                self.rows[row.addr_key] = stored
            else:
                self.rows[row.addr_key] = _updated(held, stored, changed_fields)
        return len(rows)


class _CsvFake(_MdbFake):
    """A nickname CSV as save_changes leaves it: every row with content, and no others."""

    supports_used_field = False
    is_database = False
    file_path = "oracle.csv"

    def save_changes(self, rows, changed_fields) -> int:
        self.rows = {
            row.addr_key: mdb_operations.stored_row(replace(row, used=False))
            for row in rows
            if row.has_content
        }
        return len(self.rows)


@pytest.mark.parametrize("source_type", [_MdbFake, _CsvFake], ids=["mdb", "csv"])
def test_a_reload_after_any_sync_changes_nothing(source_type) -> None:
    """After a Sync that inserts, updates or deletes rows, the next read of the source is a no-op."""
    typed = [("TD", 401), ("DS", 4001), ("DH", 401), ("C", 1901), ("TXT", 901)]
    keys = [get_addr_key(memory_type, address) for memory_type, address in typed]
    store = AddressStore(source_type({}))
    store.load_initial_data()

    def sync_then_reload(step: str, **fields: str) -> None:
        with store.edit_session(step) as session:
            for key in keys:
                for name, value in fields.items():
                    session.set_field(
                        key, name, f"{value}{key}" if name == "nickname" and value else value
                    )
        assert store.save_all_changes()
        after_sync = dict(store.visible_state)
        notified: list[set[int]] = []
        store.add_observer(lambda _store, changed: notified.append(set(changed)))
        store._on_database_update()
        store._observers.pop()
        assert notified == [], step
        assert store.visible_state == after_sync, step
        assert not store.has_unsaved_changes(), step

    sync_then_reload("insert", nickname="n_")
    sync_then_reload("update", comment="a comment")
    sync_then_reload("delete", nickname="", comment="")
