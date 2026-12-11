"""The question whether to name a PLC and add it to the folder for all PLCs, in one window."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import ttk

from ..services.workspace_mirror import workspace_folder_name

TITLE = "Workspace"


class AddPlcDialog:
    """A modal window that asks for a PLC name and whether to make the PLC's workspace.

    ClickNick shows it when the user chose one folder for all PLCs and the project has no
    PLC name. Without a name, ClickNick cannot name the PLC's folder. So the window asks for
    the name and the Yes or No in one question.

    *home* is the folder for all PLCs. On Yes, the window calls *accept* with the name that
    the user entered, without spaces at either end. *accept* returns None to close the
    window, or a message that the window shows while it stays open.
    """

    def __init__(self, parent: tk.Misc, home: Path, accept: Callable[[str], str | None]) -> None:
        self.result: str | None = None
        self._parent = parent
        self._home = home
        self._accept = accept
        self.name_var = tk.StringVar(value="")
        self.folder_var = tk.StringVar(value="")
        self.error_var = tk.StringVar(value="")

        self.window = window = tk.Toplevel(parent)
        window.title(TITLE)
        window.transient(parent)
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", self._no)
        body = ttk.Frame(window, padding=12)
        body.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            body,
            text="This project has no PLC name. Name the PLC and add it to your workspace folder?",
            wraplength=460,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 8))
        name_row = ttk.Frame(body)
        ttk.Label(name_row, text="PLC name", style="Heading.TLabel").pack(side=tk.LEFT)
        self.name_entry = ttk.Entry(name_row, textvariable=self.name_var, width=30)
        self.name_entry.pack(side=tk.LEFT, padx=(8, 0))
        name_row.pack(anchor=tk.W)
        ttk.Label(
            body,
            text="Up to 24 letters, numbers, spaces, underscores and hyphens.",
        ).pack(anchor=tk.W, pady=(2, 8))
        ttk.Label(
            body,
            textvariable=self.folder_var,
            wraplength=460,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 8))
        ttk.Label(
            body,
            text="If you choose Yes, ClickNick writes the name to the project. Save the project "
            "in CLICK to keep it. If you choose No, this project uses a temporary workspace. "
            "You can make one later in Workspace > View/Setup Workspace.",
            wraplength=460,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 8))
        ttk.Label(
            body,
            textvariable=self.error_var,
            wraplength=460,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, fill=tk.X)

        buttons = ttk.Frame(body)
        ttk.Button(buttons, text="No", command=self._no).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Yes", command=self._yes).pack(side=tk.RIGHT, padx=(0, 8))
        buttons.pack(fill=tk.X, pady=(8, 0))
        window.bind("<Return>", lambda _event: self._yes())
        window.bind("<Escape>", lambda _event: self._no())
        self.name_var.trace_add("write", lambda *_args: self._show_folder())
        self._show_folder()

    def _show_folder(self) -> None:
        """Name the folder that Yes makes, from the name entered so far."""
        try:
            folder = self._home / workspace_folder_name(self.name_var.get())
        except ValueError:
            self.folder_var.set(
                f"ClickNick will make its workspace in {self._home}, in a folder named for the PLC."
            )
            return
        self.folder_var.set(f"ClickNick will make its workspace at {folder}.")

    def _yes(self) -> None:
        name = self.name_var.get().strip()
        error = self._accept(name)
        if error is not None:
            self.error_var.set(error)
            self.name_entry.focus_set()
            return
        self.result = name
        self.window.destroy()

    def _no(self) -> None:
        self.result = None
        self.window.destroy()

    def show(self) -> str | None:
        """Wait until the user closes the window. Return the name on Yes, or None."""
        self.window.grab_set()
        self.name_entry.focus_set()
        self._parent.wait_window(self.window)
        return self.result


def ask_to_name_and_add(
    parent: tk.Misc, home: Path, accept: Callable[[str], str | None]
) -> str | None:
    """Ask for a PLC name and whether to add the PLC to *home*, the folder for all PLCs.

    Return the name on Yes, once *accept* has taken it. Return None on No, or if the user
    closed the window.
    """
    return AddPlcDialog(parent, home, accept).show()
