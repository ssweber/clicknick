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
    """Let Tk run its events, idle tasks and ``after`` callbacks for *seconds*.

    This runs Tk's main loop, as the app does. A worker thread can then hand its result to the
    Tk thread with ``after``, which fails while the main thread is outside the main loop.
    A ``quit`` that something else queued ends the loop early.
    """
    after_id = root.after(max(1, int(seconds * 1000)), root.quit)
    try:
        root.mainloop()
    finally:
        root.after_cancel(after_id)


def wait_until(
    root: tk.Misc, condition: Callable[[], Any], what: str, timeout: float = 10.0
) -> None:
    """Let Tk run until *condition* returns a true value. Fail after *timeout* seconds.

    If *condition* raises, the loop stops and the exception is raised here. A backstop
    ``quit`` that does not depend on the polling ends the loop in any case.
    """
    end = time.monotonic() + timeout
    raised: list[BaseException] = []

    def poll() -> None:
        try:
            if condition() or time.monotonic() >= end:
                root.quit()
                return
        except Exception as error:
            raised.append(error)
            root.quit()
            return
        root.after(10, poll)

    backstop = root.after(int(timeout * 1000) + 500, root.quit)
    root.after(0, poll)
    try:
        root.mainloop()
    finally:
        root.after_cancel(backstop)
    if raised:
        raise raised[0]
    if not condition():
        raise AssertionError(f"Waited {timeout:g} s for {what}.")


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


def open_cell_with_text(sheet_panel: Any, row: int, column: int, text: str) -> Any:
    """Open the cell at *row* and *column* of a Data View panel and type *text*, with no Enter.

    Return the panel's table. tksheet keeps the text only while ClickNick has the focus, so
    the table reports that the focus is in the sheet. A click on a button or a tab leaves the
    focus in ClickNick too.
    """
    sheet = sheet_panel.sheet
    sheet.see(row, column)
    sheet.select_cell(row, column)
    sheet.open_cell()
    table = sheet.MT
    assert table.text_editor.open, f"The cell at row {row}, column {column} did not open."
    sheet.set_text_editor_value(text)
    table.focus_get = lambda: sheet
    return table


def press_in_cell(table: Any, keysym: str) -> None:
    """Press *keysym* (``"Return"``, ``"Escape"``) in the open cell editor of *table*."""
    table.close_text_editor(SimpleNamespace(keysym=keysym))


def click_cell(sheet_panel: Any, row: int, column: int) -> None:
    """Press the left mouse button on the cell at *row* and *column* of a Data View panel."""
    sheet = sheet_panel.sheet
    sheet.see(row, column)
    sheet.update()
    table = sheet.MT
    x1, y1, x2, y2 = table.get_cell_coords(row, column)
    table.event_generate(
        "<ButtonPress-1>",
        x=int(x1 - table.canvasx(0) + 4),
        y=int(y1 - table.canvasy(0) + 4),
    )
    table.event_generate("<ButtonRelease-1>")


def paste_text(root: tk.Misc, sheet_panel: Any, text: str) -> None:
    """Paste *text* into a Data View panel at its selection, as Ctrl+V does.

    The text goes through the system clipboard. The clipboard holds what it held before when
    this returns.
    """
    try:
        before: str | None = root.clipboard_get()
    except tk.TclError:
        before = None
    root.clipboard_clear()
    root.clipboard_append(text)
    try:
        settle(root)
        sheet_panel.sheet.MT.ctrl_v()
        settle(root, 0.3)
    finally:
        root.clipboard_clear()
        if before is not None:
            root.clipboard_append(before)
