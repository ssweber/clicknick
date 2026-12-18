"""Tag annotation commands for live editing.

Semantic operations on bracket-syntax annotation metadata in comment fields.
All commands accept a pyrung tag name (preferred) or CLICK display address.
"""

from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING

from pyclickplc.blocks import format_block_tag, parse_block_tag
from pyrung.click import TagMeta, format_tag_meta

from ..models.address_row import initial_values_differ
from ..services.annotation_service import AnnotationService
from ..services.comment_upgrade_service import stage_comment_upgrades
from ..services.physical_response import (
    PHYSICAL_KEYS,
    cli_option,
    cli_usage,
    meta_fields,
    response_of,
)
from ..services.project_workspace import EXPORT_STAMP_NAME
from ..services.system_nickname_service import stage_system_nickname_repairs
from .dispatch import _project_status, _resolve_identifier, save_command

if TYPE_CHECKING:
    from ..data.address_store import AddressStore
    from .dispatch import DispatchContext

_BOOL_FLAGS = ("readonly", "external", "final", "public")


def _get_meta(ctx: DispatchContext, identifier: str) -> tuple[int, str | None, TagMeta, str]:
    """Resolve identifier, decompose comment into parts.

    Returns (addr_key, block_tag_str, meta, free_text).
    """
    assert ctx.store is not None
    addr_key = _resolve_identifier(ctx, identifier)
    row = ctx.store.get_visible_row(addr_key)
    if row is None:
        raise ValueError(f"{identifier} has no row in the Address Editor.")
    block_tag, meta, free_text = AnnotationService.decompose_comment(row.comment)
    if meta is None:
        meta = TagMeta()
    return addr_key, block_tag, meta, free_text


def _apply_meta(
    ctx: DispatchContext,
    identifier: str,
    addr_key: int,
    block_tag: str | None,
    meta: TagMeta,
    free_text: str,
    description: str,
) -> str:
    """Validate, recompose, and write the modified meta back to the comment field."""
    errors = AnnotationService.validate_meta(meta)
    if errors:
        raise ValueError(f"Could not change the annotations on {identifier}: {'; '.join(errors)}")

    new_comment = AnnotationService.recompose_comment(block_tag, meta, free_text)
    assert ctx.store is not None
    with ctx.store.edit_session(f"AI: {description}") as session:
        session.set_field(addr_key, "comment", new_comment)

    bracket = format_tag_meta(meta)
    result = f"OK: {identifier} -> {bracket or '(no annotations)'} (staged change)"
    warning = AnnotationService.unread_warning(meta)
    return f"{result}\nNOTE: {warning}" if warning else result


def _review(store: AddressStore) -> str:
    """Return the line that tells the user where to review staged edits and how to write them."""
    return f"Review them in the Address Editor under Changed, then {save_command(store)} them."


def _cmd_show(ctx: DispatchContext, parts: list[str]) -> str:
    if not parts:
        raise ValueError("usage: tag show <identifier>")
    identifier = parts[0]
    assert ctx.store is not None
    addr_key = _resolve_identifier(ctx, identifier)
    row = ctx.store.get_visible_row(addr_key)
    if row is None:
        raise ValueError(f"{identifier} has no row in the Address Editor.")

    block_tag, meta, free_text = AnnotationService.decompose_comment(row.comment)
    dirty = ctx.store.is_dirty(addr_key)

    lines = [
        f"address: {row.display_address}",
        f"nickname: {row.nickname!r}",
    ]
    if meta:
        bracket = format_tag_meta(meta)
        if bracket:
            lines.append(f"annotations: {bracket}")
        warning = AnnotationService.unread_warning(meta)
        if warning:
            lines.append(f"note: {warning}")
    if block_tag:
        lines.append(f"block_tag: {block_tag}")
    if free_text:
        lines.append(f"comment: {free_text!r}")
    lines.append(f"initial_value: {row.initial_value!r}")
    lines.append(f"retentive: {row.retentive}")
    if dirty:
        lines.append("status: UNSAVED")
    return "\n".join(lines)


def _cmd_repair_system_nicknames(ctx: DispatchContext, parts: list[str]) -> str:
    """Stage known vendor system-nickname repairs through the AddressStore."""
    if parts:
        raise ValueError("usage: tag repair-system-nicknames")

    assert ctx.store is not None
    repairs = stage_system_nickname_repairs(ctx.store)
    if not repairs:
        return "system nickname repair: no known corrections needed"

    if ctx.show_address_editor is not None:
        ctx.show_address_editor("changed")

    lines = [f"OK: {len(repairs)} system nickname repairs staged"]
    for repair in repairs:
        lines.append(f"{repair.display_address}: {repair.current!r} -> {repair.replacement!r}")
    lines.append(_review(ctx.store))
    return "\n".join(lines)


def _cmd_upgrade_project(ctx: DispatchContext, parts: list[str]) -> str:
    """Stage pyrung's rewrites of old annotation forms through the AddressStore."""
    if parts:
        raise ValueError("usage: tag upgrade-project")

    assert ctx.store is not None
    upgrades = stage_comment_upgrades(ctx.store)
    if not upgrades:
        return "upgrade project: every annotation is in the current form"

    staged = [upgrade for upgrade in upgrades if upgrade.staged]
    if staged and ctx.show_address_editor is not None:
        ctx.show_address_editor("changed")

    lines = [f"OK: {len(staged)} comment upgrade{'s' if len(staged) != 1 else ''} staged"]
    for upgrade in staged:
        lines.append(f"{upgrade.display_address}: {upgrade.current!r} -> {upgrade.replacement!r}")
        if upgrade.warning:
            lines.append(f"{upgrade.display_address}: {upgrade.warning}")
    for upgrade in upgrades:
        if upgrade.problem:
            lines.append(
                f"{upgrade.display_address}: ClickNick cannot upgrade this comment."
                f" Fix it by hand: {upgrade.problem}"
            )
    if staged:
        lines.append(_review(ctx.store))
    return "\n".join(lines)


def _cmd_set_flag(ctx: DispatchContext, parts: list[str]) -> str:
    if len(parts) < 2:
        raise ValueError(
            f"usage: tag set-flag <identifier> <flag>  (flags: {', '.join(_BOOL_FLAGS)})"
        )
    identifier, flag = parts[0], parts[1].lower()
    if flag not in _BOOL_FLAGS:
        raise ValueError(f"unknown flag {flag!r} (expected one of: {', '.join(_BOOL_FLAGS)})")
    addr_key, block_tag, meta, free_text = _get_meta(ctx, identifier)
    meta = replace(meta, **{flag: True})
    return _apply_meta(
        ctx, identifier, addr_key, block_tag, meta, free_text, f"tag set-flag {identifier} {flag}"
    )


def _cmd_clear_flag(ctx: DispatchContext, parts: list[str]) -> str:
    if len(parts) < 2:
        raise ValueError(
            f"usage: tag clear-flag <identifier> <flag>  (flags: {', '.join(_BOOL_FLAGS)})"
        )
    identifier, flag = parts[0], parts[1].lower()
    if flag not in _BOOL_FLAGS:
        raise ValueError(f"unknown flag {flag!r} (expected one of: {', '.join(_BOOL_FLAGS)})")
    addr_key, block_tag, meta, free_text = _get_meta(ctx, identifier)
    meta = replace(meta, **{flag: False})
    return _apply_meta(
        ctx, identifier, addr_key, block_tag, meta, free_text, f"tag clear-flag {identifier} {flag}"
    )


def _parse_choices(args: list[str]) -> dict[int | float | str, str]:
    """Parse choice arguments like 'Off:0' 'On:1' or 'Bool'."""
    if len(args) == 1 and args[0] == "Bool":
        return {0: "False", 1: "True"}
    choices: dict[int | float | str, str] = {}
    for pair in args:
        label, sep, val_str = pair.partition(":")
        if not sep or not label:
            raise ValueError(f"bad choice format {pair!r} (expected Label:value)")
        try:
            val: int | float | str = int(val_str)
        except ValueError:
            try:
                val = float(val_str)
            except ValueError:
                val = val_str
        choices[val] = label
    if not choices:
        raise ValueError("at least one choice required")
    return choices


def _cmd_set_choices(ctx: DispatchContext, parts: list[str]) -> str:
    if len(parts) < 2:
        raise ValueError("usage: tag set-choices <identifier> <Label:value> ... | Bool")
    identifier = parts[0]
    choices = _parse_choices(parts[1:])
    addr_key, block_tag, meta, free_text = _get_meta(ctx, identifier)
    meta = replace(meta, choices=choices, min=None, max=None)
    return _apply_meta(
        ctx, identifier, addr_key, block_tag, meta, free_text, f"tag set-choices {identifier}"
    )


_SET_RANGE_USAGE = "usage: tag set-range <identifier> <min> <max>"


def _number(text: str) -> int | float:
    """Return *text* as an int, or else as a float. Raise ValueError with the usage if neither."""
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"{text!r} is not a number\n{_SET_RANGE_USAGE}") from None


def _cmd_set_range(ctx: DispatchContext, parts: list[str]) -> str:
    if len(parts) < 3:
        raise ValueError(_SET_RANGE_USAGE)
    identifier = parts[0]
    min_val = _number(parts[1])
    max_val = _number(parts[2])
    addr_key, block_tag, meta, free_text = _get_meta(ctx, identifier)
    meta = replace(meta, min=min_val, max=max_val, choices=None)
    return _apply_meta(
        ctx,
        identifier,
        addr_key,
        block_tag,
        meta,
        free_text,
        f"tag set-range {identifier} {min_val} {max_val}",
    )


def _cmd_clear_constraints(ctx: DispatchContext, parts: list[str]) -> str:
    if not parts:
        raise ValueError("usage: tag clear-constraints <identifier>")
    identifier = parts[0]
    addr_key, block_tag, meta, free_text = _get_meta(ctx, identifier)
    meta = replace(meta, choices=None, min=None, max=None)
    return _apply_meta(
        ctx, identifier, addr_key, block_tag, meta, free_text, f"tag clear-constraints {identifier}"
    )


def _cmd_set_uom(ctx: DispatchContext, parts: list[str]) -> str:
    if len(parts) < 2:
        raise ValueError("usage: tag set-uom <identifier> <unit>")
    identifier, uom = parts[0], parts[1]
    addr_key, block_tag, meta, free_text = _get_meta(ctx, identifier)
    meta = replace(meta, uom=uom)
    return _apply_meta(
        ctx, identifier, addr_key, block_tag, meta, free_text, f"tag set-uom {identifier} {uom}"
    )


def _cmd_clear_uom(ctx: DispatchContext, parts: list[str]) -> str:
    if not parts:
        raise ValueError("usage: tag clear-uom <identifier>")
    identifier = parts[0]
    addr_key, block_tag, meta, free_text = _get_meta(ctx, identifier)
    meta = replace(meta, uom=None)
    return _apply_meta(
        ctx, identifier, addr_key, block_tag, meta, free_text, f"tag clear-uom {identifier}"
    )


def _set_physical_usage() -> str:
    return f"usage: tag set-physical <identifier> <name> {cli_usage()} [--system S]"


def _cmd_set_physical(ctx: DispatchContext, parts: list[str]) -> str:
    if len(parts) < 2:
        raise ValueError(_set_physical_usage())
    identifier = parts[0]
    name = parts[1]
    options = {cli_option(key): key for key in PHYSICAL_KEYS.values()}
    values: dict[str, str | bool] = {}
    system = None

    seen: set[str] = set()
    i = 2
    while i < len(parts):
        opt = parts[i].lower()
        if opt in seen:
            raise ValueError(f"{opt} is given twice")
        seen.add(opt)
        key = options.get(opt)
        if key is not None and key.is_flag:
            values[key.name] = True
            i += 1
        elif key is not None and i + 1 < len(parts):
            values[key.name] = parts[i + 1]
            i += 2
        elif opt == "--system" and i + 1 < len(parts):
            system = parts[i + 1]
            i += 2
        else:
            raise ValueError(f"unexpected argument {parts[i]!r}\n{_set_physical_usage()}")

    addr_key, block_tag, meta, free_text = _get_meta(ctx, identifier)
    meta = replace(
        meta,
        physical=name,
        system=system,
        **meta_fields(response_of(values)),
    )
    return _apply_meta(
        ctx,
        identifier,
        addr_key,
        block_tag,
        meta,
        free_text,
        f"tag set-physical {identifier} {name}",
    )


def _cmd_set_link(ctx: DispatchContext, parts: list[str]) -> str:
    if len(parts) < 2:
        raise ValueError("usage: tag set-link <identifier> <link>")
    identifier, link = parts[0], parts[1]
    addr_key, block_tag, meta, free_text = _get_meta(ctx, identifier)
    meta = replace(meta, link=link)
    return _apply_meta(
        ctx, identifier, addr_key, block_tag, meta, free_text, f"tag set-link {identifier} {link}"
    )


def _cmd_clear_physical(ctx: DispatchContext, parts: list[str]) -> str:
    if not parts:
        raise ValueError("usage: tag clear-physical <identifier>")
    identifier = parts[0]
    addr_key, block_tag, meta, free_text = _get_meta(ctx, identifier)
    meta = replace(
        meta,
        physical=None,
        link=None,
        system=None,
        **meta_fields(()),
    )
    return _apply_meta(
        ctx, identifier, addr_key, block_tag, meta, free_text, f"tag clear-physical {identifier}"
    )


#: The sentence that starts the note in rung apply's reply when it stages no tags because it
#: cannot. Review Changes shows the note that starts with it.
TAGS_NOT_STAGED = "ClickNick staged no tags from src/plc/tags.py."


class NoTagBaselineError(ValueError):
    """The workspace has no ``nicknames.pyrung.csv`` that the stamp in ``src/plc`` names."""


def _no_baseline_message(baseline: Path) -> str:
    return (
        f"{TAGS_NOT_STAGED} The workspace has no {baseline.name} from the build that wrote "
        "src/plc, so ClickNick cannot tell what you changed there. Each build writes that "
        f"file, and src/plc/{EXPORT_STAMP_NAME} to name it. Code from ClickNick 0.30.0 or "
        "earlier has neither, and so has a backup of it, even one that this version made. A "
        "copy or restore that stopped part way can leave another build's file there. "
        "Make the tag edits in the Address Editor. Or use Workspace > Reload from CLICK. "
        "It backs up src/plc first and writes both files again. Then make the edits again "
        "in the new src/plc/tags.py."
    )


def _export_tags(plc_dir: Path, out_csv: Path) -> None:
    """Write the nickname CSV of *plc_dir*'s tags.py and system_tags.py to *out_csv*.

    pyrung writes ``nicknames.pyrung.csv`` with the same code when it generates the package.
    main.py does not run, so a rung that does not build yet does not stop the tags.
    pyclickplc refuses a character that CLICK cannot hold. This function then raises
    ``ValueError`` and says where to change it.
    """
    from pyrung.click import export_project_nicknames

    if not (plc_dir / "tags.py").is_file():
        raise ValueError(
            f"{plc_dir} holds no tags.py. Use Workspace > Reload from CLICK to write it again."
        )
    try:
        export_project_nicknames(plc_dir, out_csv)
    except ValueError as exc:  # also a character that CLICK cannot hold
        raise ValueError(f"{exc} Change it in src/plc/tags.py.") from exc


def _load_export_rows(project_dir: Path):
    """Return (baseline_rows, current_rows): addr_key -> AddressRow.

    ``baseline`` is ``nicknames.pyrung.csv``: pyrung's export of the code as the build
    generated it, before any edit. ``current`` is the same export of the code on disk
    (``_export_tags``). Both come from the same kind of code, so their diff holds only the
    edits, whichever pyrung wrote that code. Raise ``NoTagBaselineError`` if
    ``nicknames.pyrung.csv`` is missing, or is not the one that the stamp in ``src/plc``
    names (``export_matches_stamp``). The stamp travels with every copy of ``src/plc``, so
    a backup, restore or sync that pairs the code with another build's export, or with
    none, ends here.
    """
    import tempfile

    from ..data.data_source import CsvDataSource
    from ..ladder.codec_warnings import pass_on, recording_import
    from ..services.project_workspace import (
        export_matches_stamp,
        plc_source_dir,
        pyrung_export_path,
    )

    baseline = pyrung_export_path(project_dir)
    if not export_matches_stamp(project_dir):
        raise NoTagBaselineError(_no_baseline_message(baseline))
    with tempfile.TemporaryDirectory(prefix="clicknick_tagapply_") as td:
        current = Path(td) / "current.csv"
        try:
            with recording_import() as (found, own):
                _export_tags(plc_source_dir(project_dir), current)
        finally:
            pass_on(found)
            # Edit Annotations, Upgrade Project and tag show name a flag that pyrung does
            # not know. tag apply does not repeat it.
            for warning in own:
                if not str(warning).startswith("pyrung does not know the flag"):
                    warnings.warn(warning, stacklevel=2)
        return (
            CsvDataSource(str(baseline)).load_all_addresses(),
            CsvDataSource(str(current)).load_all_addresses(),
        )


def _merge_meta(visible: TagMeta, base: TagMeta, cur: TagMeta) -> TagMeta:
    """Take each annotation key that tags.py changed. Keep the others as the store holds them.

    Take each unread flag (one that pyrung does not know, such as ``lock``) that tags.py
    adds. Keep each one that tags.py leaves out: a tags.py written without
    ``comment_extra=`` holds none. Only the Address Editor removes one.
    """
    changed = {
        f.name: getattr(cur, f.name)
        for f in fields(TagMeta)
        if f.name != "unread" and getattr(cur, f.name) != getattr(base, f.name)
    }
    added = tuple(flag for flag in cur.unread if flag not in visible.unread)
    return replace(visible, **changed, unread=visible.unread + added)


def _merge_block(visible: str | None, base: str | None, cur: str | None) -> str | None:
    """Take the block tag that tags.py changed, but keep each part that tags.py leaves out.

    A tags.py written without ``comment_extra=`` holds no ``<Cmd.Params ...>`` marker and
    no ``bg=``. So a block tag that tags.py removes stays, and so does the ``bg=`` of a
    block tag that tags.py changes without one. Only the Address Editor removes them.
    """
    if cur == base or cur is None:
        return visible
    if visible is not None:
        kept, changed = parse_block_tag(visible), parse_block_tag(cur)
        if kept.bg_color and not changed.bg_color and kept.tag_type == changed.tag_type:
            return format_block_tag(changed.name, changed.tag_type, kept.bg_color)
    return cur


def _merge_comment(display_address: str, visible: str, base: str, cur: str) -> str:
    """Carry what tags.py changed in a comment into the comment that the store holds.

    tags.py holds only part of a comment, because generated code leaves out the block tag
    and the text. So this splits the comment into block tag, annotations and text. It takes
    only the parts that differ between the two exports.
    """
    decompose = AnnotationService.decompose_comment
    visible_block, visible_meta, visible_text = decompose(visible)
    base_block, base_meta, base_text = decompose(base)
    cur_block, cur_meta, cur_text = decompose(cur)
    meta = _merge_meta(visible_meta or TagMeta(), base_meta or TagMeta(), cur_meta or TagMeta())
    errors = AnnotationService.validate_meta(meta)
    if errors:
        raise ValueError(
            f"{display_address}: tags.py annotations do not fit the comment "
            f"{visible!r}: {'; '.join(errors)}"
        )
    return AnnotationService.recompose_comment(
        _merge_block(visible_block, base_block, cur_block),
        meta,
        cur_text if cur_text != base_text else visible_text,
    )


def _compute_tag_changes(base_rows, cur_rows, store) -> list[tuple[int, str, str | bool]]:
    """Diff current-export against baseline-export into store field edits.

    Only fields that differ between the two exports are emitted, so exactly the
    agent's edits land. A row present in ``cur`` but absent from ``base`` is a
    brand-new tag on a previously-empty slot; it's compared against a synthesized
    default (using ``is_default_initial_value`` + ``DEFAULT_RETENTIVE``) so only
    genuinely-set fields count. A changed comment is merged into the store's
    comment part by part (``_merge_comment``). This function does not clear removals, such
    as a nickname dropped from tags.py. It serves the additive add/annotate flow, not a
    full replace.
    """
    from pyclickplc.banks import DEFAULT_RETENTIVE

    changes: list[tuple[int, str, str | bool]] = []
    for addr_key, cur in cur_rows.items():
        visible = store.get_visible_row(addr_key)
        if visible is None:
            continue  # not tracked by the store (hidden/unsupported slot)
        base = base_rows.get(addr_key)
        if base is None:
            base = replace(
                cur,
                nickname="",
                comment="",
                initial_value="",
                retentive=DEFAULT_RETENTIVE.get(cur.memory_type, False),
            )
        if cur.nickname != base.nickname:
            changes.append((addr_key, "nickname", cur.nickname))
        if cur.comment != base.comment:
            comment = _merge_comment(
                visible.display_address, visible.comment, base.comment, cur.comment
            )
            if comment != visible.comment:
                changes.append((addr_key, "comment", comment))
        if initial_values_differ(base, cur):
            changes.append((addr_key, "initial_value", cur.initial_value))
        if cur.retentive != base.retentive:
            changes.append((addr_key, "retentive", cur.retentive))
    return changes


def _not_staged(store: AddressStore, changes: list[tuple[int, str, str | bool]]) -> list[str]:
    """Return the addresses of *changes* that the Address Editor does not hold yet."""
    left: dict[int, str] = {}
    for addr_key, field_name, value in changes:
        visible = store.get_visible_row(addr_key)
        if visible is None:
            continue
        if field_name == "initial_value":
            differs = initial_values_differ(visible, replace(visible, initial_value=value))
        else:
            differs = getattr(visible, field_name) != value
        if differs:
            left.setdefault(addr_key, visible.display_address)
    return list(left.values())


def unstaged_tags_note(ctx: DispatchContext, project_dir) -> str:
    """Return a note that names the edits in src/plc/tags.py that tag apply has not staged.

    Return an empty string when there are none, or when ClickNick cannot tell.
    """
    if ctx.store is None:
        return ""
    try:
        base_rows, cur_rows = _load_export_rows(project_dir)
        left = _not_staged(ctx.store, _compute_tag_changes(base_rows, cur_rows, ctx.store))
    except Exception:  # noqa: BLE001 - tag apply reports the same failure with its reason
        return ""
    if not left:
        return ""
    tags = "tag" if len(left) == 1 else "tags"
    return (
        f"NOTE: src/plc/tags.py changes {len(left)} {tags} that are not staged ({_listed(left)}). "
        "rung apply and tag apply stage them."
    )


def _listed(addresses: list[str]) -> str:
    """Return up to six of *addresses*, joined by commas."""
    return ", ".join(addresses[:6]) + (", …" if len(addresses) > 6 else "")


def stage_tags_for_rung_apply(ctx: DispatchContext, project_dir) -> str:
    """Stage the edits in src/plc/tags.py that the Address Editor does not hold yet.

    ``rung apply`` calls this, so that the rungs and the tags that they use reach CLICK
    together. Return the sentence of the reply that says what was staged, such as "Staged 2
    tags from src/plc/tags.py (C5, C6).". ``show_staged_tags`` says where to see them. Return
    an empty string when nothing was left to stage. If the workspace has no baseline for
    tags.py, or ClickNick cannot read tags.py, stage nothing and return a note that starts
    with ``TAGS_NOT_STAGED`` and says why.
    """
    if ctx.store is None:
        return ""
    store = ctx.store
    try:
        base_rows, cur_rows = _load_export_rows(project_dir)
        changes = _compute_tag_changes(base_rows, cur_rows, store)
    except NoTagBaselineError as exc:
        return f"NOTE: {exc}"
    except Exception:  # noqa: BLE001 - tag apply reports the same failure with its reason
        return (
            f"NOTE: {TAGS_NOT_STAGED} It could not read the file. "
            "Run clicknick-cli tag apply to see why."
        )
    left = _not_staged(store, changes)
    if not left:
        return ""
    with store.edit_session("AI: tag apply") as session:
        for addr_key, field_name, value in changes:
            session.set_field(addr_key, field_name, value)
    tags = "tag" if len(left) == 1 else "tags"
    return f"Staged {len(left)} {tags} from src/plc/tags.py ({_listed(left)})."


def show_staged_tags(ctx: DispatchContext, *, in_review_changes: bool) -> str:
    """Return the sentence that says where the user reviews and Syncs the staged tags.

    With *in_review_changes*, Review Changes opens and shows them on its Tags row, with a Sync
    button. Otherwise open the Address Editor on Changed.
    """
    assert ctx.store is not None
    if in_review_changes and ctx.show_proposal is not None and ctx.store.is_database:
        return "Review Changes shows them under Tags. Sync them there."
    if ctx.show_address_editor is not None:
        ctx.show_address_editor("changed")
    return _review(ctx.store)


def _cmd_apply(ctx: DispatchContext, parts: list[str]) -> str:
    """Push the agent's src/plc/tags.py edits into the store, then open the editor.

    Diffs the export of src/plc with ``nicknames.pyrung.csv`` (``_load_export_rows``), so
    that only the edits survive. Stages them as one change and opens the Address Editor
    on Changed, for review and Sync.
    """
    from .rung_commands import _get_project_dir

    assert ctx.store is not None
    store = ctx.store

    project_dir = _get_project_dir(ctx)
    base_rows, cur_rows = _load_export_rows(project_dir)
    changes = _compute_tag_changes(base_rows, cur_rows, store)

    if not changes:
        return "tag apply: no changes. src/plc holds no tag edits."

    with store.edit_session("AI: tag apply") as session:
        for addr_key, field_name, value in changes:
            session.set_field(addr_key, field_name, value)

    n_rows = len({addr_key for addr_key, _, _ in changes})
    if ctx.show_address_editor is not None:
        ctx.show_address_editor("changed")
    return f"OK: {n_rows} tag{'s' if n_rows != 1 else ''} changed\n{_review(store)}"


EXPORT_USAGE = "usage: tag export --file PATH [FILTER] [--flag FLAG]... [--regex PATTERN]"


@dataclass(frozen=True)
class _ExportArgs:
    file: str
    filter_text: str
    flags: tuple[str, ...]
    regex: re.Pattern[str] | None


def _export_args(parts: list[str]) -> _ExportArgs:
    """Read the words after ``tag export``. Raise ``ValueError`` that says what to change."""
    file: str | None = None
    flags: list[str] = []
    pattern: str | None = None
    words: list[str] = []
    i = 0
    while i < len(parts):
        word = parts[i]
        if word in ("--file", "--flag", "--regex"):
            if i + 1 >= len(parts):
                raise ValueError(f"{word} needs a value.\n{EXPORT_USAGE}")
            value = parts[i + 1]
            if word == "--flag":
                flag = value.lower()
                if flag not in _BOOL_FLAGS:
                    raise ValueError(
                        f"unknown flag {value!r} (expected one of: {', '.join(_BOOL_FLAGS)})"
                    )
                if flag not in flags:
                    flags.append(flag)
            elif word == "--file":
                if file is not None:
                    raise ValueError(f"--file is given twice. Give one file.\n{EXPORT_USAGE}")
                file = value
            else:
                if pattern is not None:
                    raise ValueError(f"--regex is given twice. Join the patterns.\n{EXPORT_USAGE}")
                pattern = value
            i += 2
        elif word.startswith("--"):
            option = word.split("=", 1)[0]
            if "=" in word and option in ("--file", "--flag", "--regex"):
                raise ValueError(
                    f"Write {option} and its value as two words, such as {option} VALUE.\n"
                    f"{EXPORT_USAGE}"
                )
            raise ValueError(f"unexpected option {word!r}\n{EXPORT_USAGE}")
        else:
            words.append(word)
            i += 1
    if file is None:
        raise ValueError(f"--file is required. It names the CSV file to write.\n{EXPORT_USAGE}")
    regex = None
    if pattern is not None:
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(
                f"--regex {pattern!r} is not a regular expression: {exc}. "
                "Fix the pattern and run the command again."
            ) from exc
    return _ExportArgs(file, " ".join(words), tuple(flags), regex)


def _cmd_export(ctx: DispatchContext, parts: list[str]) -> str:
    """Write the tags that match the filter to a nickname CSV.

    The filter text is the Address Editor's (``parse_text_filter``). ``--flag`` and
    ``--regex`` narrow the rows further. The file is the one that File > Export to CSV
    writes, from the Address Editor's current rows, unsaved edits included.
    """
    from ..data.data_source import CsvDataSource
    from ..services.row_filter import parse_text_filter

    args = _export_args(parts)
    path = Path(args.file)
    if not path.is_absolute():
        raise ValueError(
            f"--file {args.file!r} is a relative path. clicknick-cli turns it into a full path "
            "before it sends the command, so a command that arrives like this did not come "
            "from clicknick-cli. Give the full path."
        )
    assert ctx.store is not None
    store = ctx.store

    every_row = list(store.visible_state.values())
    text_filter = parse_text_filter(args.filter_text, every_row, ctx.analysis)
    if text_filter.needs_program:
        status = _project_status(ctx)
        raise ValueError(
            f"The filter {text_filter.prefix}: reads the program, and the program analysis is "
            f"not ready{f' ({status})' if status else ''}. Wait until the workspace is built, "
            "then run the command again."
        )

    def kept(row) -> bool:
        if not text_filter.matches(row):
            return False
        if args.regex is not None and not any(
            args.regex.search(text) for text in (row.display_address, row.nickname, row.comment)
        ):
            return False
        if args.flags:
            meta = AnnotationService.decompose_comment(row.comment)[1]
            if meta is None or not all(getattr(meta, flag) for flag in args.flags):
                return False
        return True

    selected = [row for row in every_row if row.nickname and kept(row)]
    if not selected:
        raise ValueError(
            "No tag with a nickname matches, so ClickNick wrote no file. "
            "Loosen the filter, --flag or --regex and run the command again."
        )

    if not path.parent.is_dir():
        raise ValueError(f"The folder {path.parent} does not exist. Create it, then run again.")
    try:
        count = CsvDataSource(str(path)).write_rows(selected)
    except (OSError, ValueError) as exc:
        raise ValueError(f"Could not write {path}: {exc}") from exc

    unsaved = sum(1 for row in selected if store.is_dirty(row.addr_key))
    noun = "tag" if count == 1 else "tags"
    if count == 1:
        edits = "It has unsaved edits." if unsaved else "It has no unsaved edits."
    elif unsaved:
        edits = f"{unsaved} of them have unsaved edits."
    else:
        edits = "None of them have unsaved edits."
    reply = f"Wrote {count} {noun} to {path}. {edits}"
    # The window shows this notice above the rows, when the analysis stopped at a rung it
    # could not read: the list may then be incomplete.
    return f"{reply}\nNOTE: {text_filter.notice}" if text_filter.notice else reply


_SUBCOMMANDS = {
    "show": _cmd_show,
    "export": _cmd_export,
    "repair-system-nicknames": _cmd_repair_system_nicknames,
    "upgrade-project": _cmd_upgrade_project,
    "apply": _cmd_apply,
    "set-flag": _cmd_set_flag,
    "clear-flag": _cmd_clear_flag,
    "set-choices": _cmd_set_choices,
    "set-range": _cmd_set_range,
    "clear-constraints": _cmd_clear_constraints,
    "set-uom": _cmd_set_uom,
    "clear-uom": _cmd_clear_uom,
    "set-physical": _cmd_set_physical,
    "set-link": _cmd_set_link,
    "clear-physical": _cmd_clear_physical,
}


def dispatch_tag(ctx: DispatchContext, parts: list[str]) -> str:
    """Route ``tag <subcommand> ...`` to the right handler."""
    if not parts:
        raise ValueError(f"usage: tag <subcommand> ...  (subcommands: {', '.join(_SUBCOMMANDS)})")

    sub = parts[0].lower()
    handler = _SUBCOMMANDS.get(sub)
    if handler is None:
        raise ValueError(f"unknown tag subcommand {sub!r} (expected: {', '.join(_SUBCOMMANDS)})")
    return handler(ctx, parts[1:])
