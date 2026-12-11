"""The window that asks where to move a workspace and what to name its folder."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, ttk

TITLE = "Move or Rename Workspace"
_WRAP = 460


class MoveWorkspaceDialog:
    """A modal window that asks for the folder that a workspace moves into, and its new name.

    *workspace* is the workspace's folder now. The window starts with its parent folder and
    *name*. A rename keeps the parent folder and changes the name. On Move, the window calls
    *accept* with the new folder. *accept* returns None to close the window, or a message
    that the window shows while it stays open.
    """

    def __init__(
        self,
        parent: tk.Misc,
        workspace: Path,
        name: str,
        accept: Callable[[Path], str | None],
    ) -> None:
        self.result: Path | None = None
        self._parent = parent
        self._accept = accept
        self.parent_var = tk.StringVar(value=str(workspace.parent))
        self.name_var = tk.StringVar(value=name)
        self.target_var = tk.StringVar(value="")
        self.error_var = tk.StringVar(value="")

        self.window = window = tk.Toplevel(parent)
        window.title(TITLE)
        window.transient(parent)
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", self._cancel)
        body = ttk.Frame(window, padding=12)
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(1, weight=1)

        ttk.Label(
            body,
            text=f"The workspace is at {workspace}. ClickNick moves the whole folder and keeps "
            "this PLC paired with it. The new folder must be new or empty.",
            wraplength=_WRAP,
            justify=tk.LEFT,
        ).grid(row=0, column=0, columnspan=3, sticky=tk.W, pady=(0, 8))
        ttk.Label(body, text="Move into", style="Heading.TLabel").grid(row=1, column=0, sticky=tk.W)
        ttk.Entry(body, textvariable=self.parent_var, width=48).grid(
            row=1, column=1, sticky=tk.EW, padx=(8, 0)
        )
        ttk.Button(body, text="Browse...", command=self._browse).grid(
            row=1, column=2, sticky=tk.W, padx=(8, 0)
        )
        ttk.Label(body, text="Folder name", style="Heading.TLabel").grid(
            row=2, column=0, sticky=tk.W, pady=(6, 0)
        )
        self.name_entry = ttk.Entry(body, textvariable=self.name_var, width=30)
        self.name_entry.grid(row=2, column=1, sticky=tk.W, padx=(8, 0), pady=(6, 0))
        ttk.Label(body, textvariable=self.target_var, wraplength=_WRAP, justify=tk.LEFT).grid(
            row=3, column=0, columnspan=3, sticky=tk.W, pady=(8, 0)
        )
        ttk.Label(body, textvariable=self.error_var, wraplength=_WRAP, justify=tk.LEFT).grid(
            row=4, column=0, columnspan=3, sticky=tk.W, pady=(8, 0)
        )

        buttons = ttk.Frame(body)
        ttk.Button(buttons, text="Cancel", command=self._cancel).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="Move", command=self._move).pack(side=tk.RIGHT, padx=(0, 8))
        buttons.grid(row=5, column=0, columnspan=3, sticky=tk.EW, pady=(12, 0))
        window.bind("<Return>", lambda _event: self._move())
        window.bind("<Escape>", lambda _event: self._cancel())
        self.parent_var.trace_add("write", lambda *_args: self._show_target())
        self.name_var.trace_add("write", lambda *_args: self._show_target())
        self._show_target()

    def target(self) -> Path:
        """Return the folder that the entries name."""
        return Path(self.parent_var.get().strip()) / self.name_var.get().strip()

    def _show_target(self) -> None:
        self.target_var.set(f"ClickNick will move the workspace to {self.target()}.")

    def _browse(self) -> None:
        current = Path(self.parent_var.get().strip())
        selected = filedialog.askdirectory(
            title="Choose the folder to move the workspace into",
            initialdir=current if current.is_dir() else None,
            mustexist=False,
            parent=self.window,
        )
        if selected:
            self.parent_var.set(str(Path(selected)))

    def _move(self) -> None:
        if not Path(self.parent_var.get().strip()).is_absolute():
            self.error_var.set("Enter the full path of the folder to move the workspace into.")
            return
        target = self.target()
        error = self._accept(target)
        if error is not None:
            self.error_var.set(error)
            self.name_entry.focus_set()
            return
        self.result = target
        self.window.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.window.destroy()

    def show(self) -> Path | None:
        """Wait until the user closes the window. Return the new folder after a move, or None."""
        self.window.grab_set()
        self.name_entry.focus_set()
        self._parent.wait_window(self.window)
        return self.result


def ask_where_to_move(
    parent: tk.Misc, workspace: Path, name: str, accept: Callable[[Path], str | None]
) -> Path | None:
    """Ask where to move the workspace at *workspace*, starting with the folder name *name*.

    Return the new folder once *accept* has moved the workspace there. Return None if the
    user cancelled.
    """
    return MoveWorkspaceDialog(parent, workspace, name, accept).show()
