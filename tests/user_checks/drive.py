"""Drive ClickNick's real windows as a user does, with Tk calls and synthetic Tk events.

Nothing here moves the mouse or sends keys to Windows. A window may show on the desktop, but
the input goes to Tk only.
"""

from __future__ import annotations

import time
import tkinter as tk
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from pyclickplc.addresses import get_addr_key


def settle(root: tk.Misc, seconds: float = 0.05) -> None:
    """Let Tk run its events, idle tasks and ``after`` callbacks for *seconds*."""
    end = time.monotonic() + seconds
    while True:
        root.update()
        if time.monotonic() >= end:
            return
        time.sleep(0.01)


def wait_until(
    root: tk.Misc, condition: Callable[[], Any], what: str, timeout: float = 10.0
) -> None:
    """Let Tk run until *condition* returns a true value. Fail after *timeout* seconds."""
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= end:
            raise AssertionError(f"Waited {timeout:g} s for {what}.")
        settle(root, 0.02)


def choose_menu(window: tk.Misc, *labels: str) -> None:
    """Choose the menu entry that *labels* name in *window*'s menu bar, as a user clicks it.

    ``choose_menu(root, "File", "Load Nicknames from CSV...")`` opens File and chooses the
    entry.
    """
    menu = window.nametowidget(window["menu"])
    for depth, label in enumerate(labels):
        index = _entry_index(menu, label)
        if depth == len(labels) - 1:
            menu.invoke(index)
            return
        menu = menu.nametowidget(menu.entrycget(index, "menu"))


def _entry_index(menu: tk.Menu, label: str) -> int:
    end = menu.index("end")
    labels = []
    for index in range(0 if end is None else end + 1):
        if menu.type(index) in ("separator", "tearoff"):
            continue
        labels.append(menu.entrycget(index, "label"))
        if labels[-1] == label:
            return index
    raise AssertionError(f"The menu has no entry {label!r}. It has {labels}.")


def type_into_cell(sheet_panel: Any, address: str, column: int, text: str) -> None:
    """Type *text* into the cell of *address* (``"C1"``) and *column*, then press Enter.

    *sheet_panel* is an Address Editor panel. The cell editor opens as a double-click opens
    it. tksheet keeps the text only while ClickNick has the focus, so the panel's table
    reports that it has the focus.
    """
    memory_type = address.rstrip("0123456789")
    addr_key = get_addr_key(memory_type, int(address[len(memory_type) :]))
    data_index = next(
        index for index, row in enumerate(sheet_panel.rows) if row.addr_key == addr_key
    )
    sheet = sheet_panel.sheet
    shown_row = sheet.data_row_to_displayed(data_index)
    sheet.see(shown_row, column)
    sheet.select_cell(shown_row, column)
    sheet.open_cell()
    table = sheet.MT
    assert table.text_editor.open, f"The cell of {address} did not open for editing."
    sheet.set_text_editor_value(text)
    table.focus_get = lambda: table.text_editor.tktext
    try:
        table.close_text_editor(SimpleNamespace(keysym="Return"))
    finally:
        del table.focus_get


def tree_item(tree: Any, *texts: str) -> str:
    """Return the item that *texts* name in *tree*, one text for each level from the top.

    An item matches a text when its own text is the text, or starts with the text and a
    space. A leaf shows its address after its name.
    """
    parent = ""
    for text in texts:
        children = tree.get_children(parent)
        shown = [str(tree.item(child, "text")) for child in children]
        matches = [
            child
            for child, label in zip(children, shown, strict=True)
            if label == text or label.startswith(f"{text} ")
        ]
        if not matches:
            raise AssertionError(f"The tree has no {text!r} under {parent or 'the top'}: {shown}")
        parent = matches[0]
    return parent


def double_click_tree_item(tree: Any, item: str) -> None:
    """Open the parents of *item* and double-click it, as a user does.

    Tk counts two presses at the same place in quick succession as a double-click. The first
    press selects the item.
    """
    parent = tree.parent(item)
    while parent:
        tree.item(parent, open=True)
        parent = tree.parent(parent)
    tree.see(item)
    tree.update()
    box = tree.bbox(item)
    assert box, "The item is not on the screen, so it cannot be clicked."
    left, top, width, height = box
    x, y = left + width // 2, top + height // 2
    for _ in range(2):
        tree.event_generate("<ButtonPress-1>", x=x, y=y)
        tree.event_generate("<ButtonRelease-1>", x=x, y=y)
    assert tree.selection() == (item,), "The double-click did not select the item."
