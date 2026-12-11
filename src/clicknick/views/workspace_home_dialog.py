"""The question where ClickNick makes new workspaces: one folder for all PLCs, or one per PLC."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..services.settings_file import WorkspaceHome
from ..services.workspace_mirror import default_workspace_home

TITLE = "Where to Create Workspaces"
ONE_FOLDER = "One folder for all my PLCs"
EACH_PLC = "Let me choose a folder for each PLC"


class WorkspaceHomeDialog:
    """A modal window that asks where ClickNick makes new workspaces."""

    def __init__(self, parent: tk.Misc, current: WorkspaceHome | None) -> None:
        self.result: WorkspaceHome | None = None
        self._parent = parent
        one_folder = current is None or current.folder is not None
        folder = current.folder if current is not None and current.folder else None
        self.choice_var = tk.StringVar(value="one" if one_folder else "each")
        self.folder_var = tk.StringVar(value=str(folder or default_workspace_home()))

        self.window = window = tk.Toplevel(parent)
        window.title(TITLE)
        window.transient(parent)
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", self._cancel)
        body = ttk.Frame(window, padding=12)
        body.pack(fill=tk.BOTH, expand=True)

        ttk.Label(body, text="Where should ClickNick make the workspace for each PLC?").pack(
            anchor=tk.W, pady=(0, 8)
        )
        ttk.Radiobutton(
            body,
            text=ONE_FOLDER,
            variable=self.choice_var,
            value="one",
            command=self._show_choice,
        ).pack(anchor=tk.W)
        folder_row = ttk.Frame(body)
        self.folder_entry = ttk.Entry(folder_row, textvariable=self.folder_var, width=50)
        self.folder_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.browse_button = ttk.Button(folder_row, text="Browse...", command=self._browse)
        self.browse_button.pack(side=tk.LEFT, padx=(8, 0))
        folder_row.pack(fill=tk.X, padx=(20, 0), pady=(4, 0))
        ttk.Label(
            body,
            text="When you open a project whose PLC has no workspace, ClickNick asks whether "
            "to make one here, in a folder named for the PLC.",
            style="Status.TLabel",
            wraplength=460,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, padx=(20, 0), pady=(4, 10))
        ttk.Radiobutton(
            body,
            text=EACH_PLC,
            variable=self.choice_var,
            value="each",
            command=self._show_choice,
        ).pack(anchor=tk.W)
        ttk.Label(
            body,
            text="A project uses a temporary workspace until you choose its folder in "
            "Workspace setup.",
            style="Status.TLabel",
            wraplength=460,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, padx=(20, 0), pady=(4, 10))
        ttk.Label(
            body,
            text="This applies to new workspaces only. Existing workspaces stay where they are.",
            wraplength=480,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 10))

        buttons = ttk.Frame(body)
        ttk.Button(buttons, text="Cancel", command=self._cancel).pack(side=tk.RIGHT)
        ttk.Button(buttons, text="OK", command=self._ok).pack(side=tk.RIGHT, padx=(0, 8))
        buttons.pack(fill=tk.X)
        window.bind("<Escape>", lambda _event: self._cancel())
        self._show_choice()

    def _show_choice(self) -> None:
        """Enable the folder field only for one folder for all PLCs."""
        state = tk.NORMAL if self.choice_var.get() == "one" else tk.DISABLED
        self.folder_entry.configure(state=state)
        self.browse_button.configure(state=state)

    def _browse(self) -> None:
        current = Path(self.folder_var.get().strip() or default_workspace_home())
        selected = filedialog.askdirectory(
            title="Choose the folder for all your PLCs' workspaces",
            initialdir=current if current.is_dir() else current.parent,
            mustexist=False,
            parent=self.window,
        )
        if selected:
            self.folder_var.set(str(Path(selected)))

    def _ok(self) -> None:
        if self.choice_var.get() == "each":
            self.result = WorkspaceHome()
            self.window.destroy()
            return
        text = self.folder_var.get().strip()
        folder = Path(text).expanduser() if text else None
        if folder is None or not folder.is_absolute():
            messagebox.showerror(
                TITLE,
                "Enter the full path of a folder, starting with its drive.",
                parent=self.window,
            )
            return
        if folder.exists() and not folder.is_dir():
            messagebox.showerror(TITLE, f"{folder} is a file. Choose a folder.", parent=self.window)
            return
        self.result = WorkspaceHome(folder)
        self.window.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.window.destroy()

    def show(self) -> WorkspaceHome | None:
        """Wait until the user closes the window. Return the choice, or None if cancelled."""
        self.window.grab_set()
        self.folder_entry.focus_set()
        self._parent.wait_window(self.window)
        return self.result


def ask_workspace_home(parent: tk.Misc, current: WorkspaceHome | None) -> WorkspaceHome | None:
    """Ask where ClickNick makes new workspaces, starting from *current*.

    Return the user's choice, or None if the user closed the window without one.
    """
    return WorkspaceHomeDialog(parent, current).show()
