"""The Address Editor's filter text, as one matcher that the window and the CLI share.

The window's Filter box and ``clicknick-cli tag export`` both read the filter text with
``parse_text_filter``, so the same text selects the same rows in both. This module imports
no tkinter.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ..models.address_row import AddressRow
from ..utils.filters import parse_analysis_prefix, text_matches_filter
from ..utils.rename_helpers import nickname_under
from .analysis_service import filter_stop_notice


def resolve_analysis_prefix(
    prefix: str, arg: str | None, rows: Sequence[AddressRow], svc: Any | None
) -> set[int] | None:
    """Return the addr_keys that the analysis prefix selects, or None if it selects no set.

    *svc* is the connection's AnalysisService, or None. None is returned when the prefix is
    ``tree:`` with no name, or when the prefix reads the program and *svc* is not available.
    """
    if prefix == "tree":
        # tree:Name selects an Outline item. It matches the row whose nickname is Name
        # and the rows whose nicknames continue Name after an underscore.
        if not arg:
            return None
        # The match is case-sensitive, as in Rename.
        return {row.addr_key for row in rows if nickname_under(row.nickname, arg)}

    if svc is None or not svc.is_available:
        return None

    if prefix in ("input", "output", "pivot", "isolated"):
        return svc.get_role_keys(prefix)

    if prefix in ("upstream", "downstream"):
        if not arg:
            return set()
        tag = svc.known_tag(arg)
        if tag is None:
            # The program names a system point by its system tag, not by its nickname.
            point = next(
                (r for r in rows if r.memory_type in ("SC", "SD") and r.nickname == arg),
                None,
            )
            tag = svc.known_tag(point.display_address) if point is not None else None
        if tag is None:
            return set()
        if prefix == "upstream":
            return svc.get_upstream_keys(tag)
        return svc.get_downstream_keys(tag)

    return None


def program_notice(prefix: str, svc: Any | None) -> str:
    """Return the notice for the results of *prefix*, or "" if they need none.

    The filters that read the built program stop at each rung that ClickNick could not
    read, and at each rung that CLICK's Syntax Check refuses (``program_stops``).
    ``tree:`` reads only the nicknames.
    """
    if prefix == "tree" or svc is None or not svc.is_available:
        return ""
    return filter_stop_notice(svc.program_stops)


@dataclass(frozen=True)
class TextFilter:
    """The filter text of the Address Editor, read into the rows it keeps.

    ``keys`` is the set of rows that an analysis prefix selects, or None if the text has no
    prefix that selects a set. ``text`` is the lowercase pattern with its anchors removed.
    ``needs_program`` is True when the prefix reads the built program and the analysis is
    not available. The window then keeps every row, and the CLI refuses.
    """

    prefix: str | None
    keys: frozenset[int] | None
    text: str
    anchor_start: bool
    anchor_end: bool
    notice: str
    needs_program: bool

    @property
    def is_empty(self) -> bool:
        """True when the filter keeps every row."""
        return not self.text and self.keys is None

    def matches(self, row: AddressRow) -> bool:
        """Return True if *row* is in the analysis set and *text* matches its fields.

        The text is matched without regard to case against the address, the nickname and the
        comment. One of the three is enough.
        """
        if self.keys is not None and row.addr_key not in self.keys:
            return False
        if not self.text:
            return True
        return any(
            text_matches_filter(field.lower(), self.text, self.anchor_start, self.anchor_end)
            for field in (row.display_address, row.nickname, row.comment)
        )


def parse_text_filter(raw_filter: str, rows: Sequence[AddressRow], svc: Any | None) -> TextFilter:
    """Read *raw_filter*, the text of the Address Editor's Filter box, into a TextFilter.

    The text can start with an analysis prefix (``input:``, ``upstream:Tag``, ``tree:Name``
    and the others). The rest is a pattern with the optional anchors ``^`` and ``$``. *rows*
    are the rows that ``tree:`` and ``upstream:`` look through. *svc* is the connection's
    AnalysisService, or None.
    """
    prefix, arg, remaining = parse_analysis_prefix(raw_filter)

    keys: set[int] | None = None
    notice = ""
    needs_program = False
    if prefix is not None:
        keys = resolve_analysis_prefix(prefix, arg, rows, svc)
        notice = program_notice(prefix, svc)
        needs_program = prefix != "tree" and (svc is None or not svc.is_available)

    anchor_start = remaining.startswith("^")
    anchor_end = remaining.endswith("$")
    text = remaining.lower()
    if anchor_start:
        text = text[1:]
    if anchor_end:
        text = text[:-1]

    return TextFilter(
        prefix=prefix,
        keys=None if keys is None else frozenset(keys),
        text=text,
        anchor_start=anchor_start,
        anchor_end=anchor_end,
        notice=notice,
        needs_program=needs_program,
    )
