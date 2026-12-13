"""Rewrite old annotation forms in nickname comments and stage the rewrites (Upgrade Project).

pyrung reads only the current annotation form and refuses an old one, such as
``profile=pulse:on_dwell=8ms|off_dwell=8ms``. pyrung's numbered migrations rewrite it
(``flasher_on=8ms, flasher_off=8ms``). This module stages every rewrite in one edit
session, so the user reviews them on the Changed tab and Syncs. ClickNick itself has no
knowledge of the old forms.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pyrung.click import comment_needs_upgrade, old_form_tokens, upgrade_comment

from .annotation_service import AnnotationService

if TYPE_CHECKING:
    from ..data.address_store import AddressStore


@dataclass(frozen=True)
class CommentUpgrade:
    """One comment with an old annotation form.

    ``replacement`` is the upgraded comment. ``problem`` says why pyrung still refuses it,
    for example an old token that no migration reads. ClickNick leaves such a comment for
    the user to fix. ``warning`` names a flag in the replacement that pyrung does not know,
    such as a misspelt ``readonyl``. pyrung reads the comment, so the rewrite is staged.
    """

    addr_key: int
    display_address: str
    current: str
    replacement: str
    problem: str = ""
    warning: str = ""

    @property
    def staged(self) -> bool:
        """Return True if Upgrade Project writes the replacement into the store."""
        return not self.problem and self.replacement != self.current


def _check(replacement: str) -> tuple[str, str]:
    """Return why pyrung refuses *replacement* and a warning about its unknown flags.

    Each is ``""`` when there is nothing to say. A comment that pyrung refuses gets no
    warning.
    """
    tokens = old_form_tokens(replacement)
    if tokens:
        if len(tokens) == 1:
            return f"the old setting {tokens[0]} has no upgrade", ""
        return f"the old settings {', '.join(tokens)} have no upgrade", ""
    try:
        _block_tag, meta, _free_text = AnnotationService.decompose_comment(replacement)
    except ValueError as exc:
        return str(exc), ""
    return "", AnnotationService.unread_warning(meta)


def find_comment_upgrades(store: AddressStore) -> tuple[CommentUpgrade, ...]:
    """Return every comment that holds an old annotation form. Do not change the store."""
    found: list[CommentUpgrade] = []
    for addr_key, row in store.visible_state.items():
        comment = row.comment
        # Skip comments that have no "[" metadata group. Most have none, and pyrung's check
        # needs one.
        if "[" not in comment or not comment_needs_upgrade(comment):
            continue
        replacement = upgrade_comment(comment)
        problem, warning = _check(replacement)
        found.append(
            CommentUpgrade(
                addr_key=addr_key,
                display_address=row.display_address,
                current=comment,
                replacement=replacement,
                problem=problem,
                warning=warning,
            )
        )
    return tuple(found)


def stage_comment_upgrades(store: AddressStore) -> tuple[CommentUpgrade, ...]:
    """Stage every rewrite in one edit session, and return every comment found.

    A comment that pyrung would still refuse is returned with its problem but is not
    staged.
    """
    upgrades = find_comment_upgrades(store)
    changed = [upgrade for upgrade in upgrades if upgrade.staged]
    if changed:
        with store.edit_session("Upgrade Project annotations") as session:
            for upgrade in changed:
                session.set_field(upgrade.addr_key, "comment", upgrade.replacement)
    return upgrades
