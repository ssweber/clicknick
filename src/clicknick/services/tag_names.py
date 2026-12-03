"""Name each address the way pyrung does, by asking pyrung's own reader.

A workspace's program and its simulation name each address by the tag that pyrung reads
from the workspace's ``nicknames.csv``. pyrung decides how it reads a nickname, such as
whether it strips spaces and which rows it refuses. ClickNick does not copy those rules.
It calls pyrung's own reader (``TagMap.from_nickname_file``) and maps addresses by the
result. This module uses no tkinter and no store.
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
