"""Name each address the way pyrung does, by asking pyrung's own reader.

A workspace's program and its simulation name each address by the tag that pyrung reads
from the workspace's ``nicknames.csv``. pyrung decides how it reads a nickname, such as
whether it strips spaces and which rows it refuses. ClickNick does not copy those rules.
It calls pyrung's own reader (``TagMap.from_nickname_file``) and maps addresses by the
result. ``name_word`` and ``expression_word`` write a tag name in a console line as pyrung
reads it back. This module uses no tkinter and no store.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import cache
from pathlib import Path

from pyclickplc.addresses import format_address_display, get_addr_key, parse_addr_key
from pyrung.click import TagMap


def tag_names(nickname_csv: Path | None, keys: Iterable[int]) -> dict[int, str]:
    """Return the tag name of each address in *keys*, as the program read from *nickname_csv*.

    An address that pyrung reads a nickname for gets that nickname as its tag name. An SC or
    SD address that pyrung has a system tag for gets the name of that tag, such as
    ``rtc.month`` for SD21, with or without a file. Any other address gets its display
    address (``"X001"``) as its name.

    Raise OSError when the file cannot be read. Raise ValueError when pyrung refuses the
    file, as building the program from it would.
    """
    tag_map = TagMap({}) if nickname_csv is None else TagMap.from_nickname_file(nickname_csv)
    mapped = {
        get_addr_key(slot.memory_type, slot.address): slot.logical_name
        for slot in tag_map.mapped_slots()
    }
    return {key: mapped.get(key) or format_address_display(*parse_addr_key(key)) for key in keys}


@cache
def system_tag_keys() -> frozenset[int]:
    """Return the addr_key of each address that pyrung has a system tag for.

    The program names such an address by its system tag, whatever nickname CLICK has for it.
    """
    return frozenset(
        get_addr_key(slot.memory_type, slot.address) for slot in TagMap({}).mapped_slots()
    )


@cache
def system_tag_addresses() -> dict[str, str]:
    """Return the CLICK address of each pyrung system tag, such as ``SC4`` for ``sys.clock_10ms``."""
    return {
        slot.logical_name: format_address_display(slot.memory_type, slot.address)
        for slot in TagMap({}).mapped_slots()
    }


def is_clock_tag(name: str) -> bool:
    """Return True if *name* is pyrung's tag for an address of the PLC's date and time.

    The program reads them in SD19 to SD26. It sets them with SD29 to SD36, SC53 and SC55.
    """
    return name.startswith("rtc.") and name in system_tag_addresses()


def _quoted(name: str) -> str:
    quote = "'" if '"' in name else '"'
    return f"{quote}{name}{quote}"


def name_word(name: str) -> str:
    """Return the tag name or CLICK address *name* as one word of a console line.

    pyrung's console splits a line at every character for which ``str.isspace()`` is True,
    unless the character is inside quotes. It reads a tag name in quotes as the name without
    them. So a name that holds whitespace goes in quotes, and so does a name that starts with
    a quote. pyrung's ``quote_name`` writes a name the same way. So a line that ClickNick
    sends reads the same as the line that a pyrung recording writes.
    """
    if not name or (name[0] not in "'\"" and not any(ch.isspace() for ch in name)):
        return name
    return _quoted(name)


#: The characters that put a name in quotes in an expression: the operators at which pyrung's
#: expression parser ends a bare tag name, the brackets of an index, and the quotes.
_EXPRESSION_STOPS = frozenset(",&|()=!<>~[]'\"")


def expression_word(name: str) -> str:
    """Return the tag name or CLICK address *name* as a tag in a console expression.

    A ``run until`` line reads its condition with pyrung's expression parser. That parser reads a
    bare tag name only if the name starts with a letter or ``_``. A bare name also ends at
    whitespace and at an operator such as ``&`` or ``(``. A name that does not start with a
    letter or ``_``, or that holds whitespace or an operator, goes in quotes, the same as in
    :func:`name_word`. The parser reads a name in quotes as the name without them.
    """
    if not name or (
        (name[0].isalpha() or name[0] == "_")
        and not any(ch.isspace() or ch in _EXPRESSION_STOPS for ch in name)
    ):
        return name
    return _quoted(name)
