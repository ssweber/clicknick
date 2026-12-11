"""The Workspace setup window: this PLC's workspace, how to set one up, and where new ones go.

The window only shows what ``WorkspaceController`` hands it (``SetupView``) and calls the
controller's actions (``SetupActions``). The controller builds a new ``SetupView`` each time
the main window refreshes.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tkinter import ttk

from .workspace_home_dialog import EACH_PLC, ONE_FOLDER

TITLE = "Workspace setup"
# The width at which long paths and notes wrap
_WRAP = 440


@dataclass(frozen=True)
class SetupView:
    """What the Workspace setup window shows."""

    # CLICK's PLC name for the project, or None if it has none
    plc_name: str | None
    # The workspace that the project uses, or None for a temporary workspace
    workspace: Path | None
    # Why the project has no workspace of its own, or ""
    note: str
    # The text of the button that adds the PLC to the folder for all PLCs. None hides it.
    add_button: str | None
    # What that button makes
    add_detail: str
    # The known workspaces of the PLC, without the one that the project uses
    known: tuple[str, ...]
    # "one" for one folder for all PLCs, "each" for a folder for each PLC, "" if not chosen
    home_choice: str
    # The folder for all PLCs, or the folder that "one" would use
    home_folder: Path
    # Why ClickNick cannot read or change where new workspaces go, or None
    home_error: str | None


@dataclass(frozen=True)
class SetupActions:
    """What the window's buttons and lists call."""

    open_folder: Callable[[], None]
    move: Callable[[], None]
    add: Callable[[], None]
    # Called with the path that the user picked in the list of known workspaces
    known_selected: Callable[[str], None]
    find_existing: Callable[[], None]
    choose_folder: Callable[[], None]
    # Called with "one" or "each"
    choose_home: Callable[[str], None]
    change_home_folder: Callable[[], None]
    close: Callable[[], None]


def _heading(parent: tk.Misc, text: str) -> ttk.Label:
    return ttk.Label(parent, text=text, style="Heading.TLabel")


class WorkspaceSetupWindow:
    """The Workspace setup window, with three groups.

    - **This PLC**: the PLC name and the workspace that the project uses. While the project
      has a workspace, its buttons open the folder, move or rename it, and switch to another
      workspace.
    - **Set up this PLC**: the ways to give the PLC a workspace. The group shows only while
      the project has no workspace of its own.
    - **Where new workspaces go (every PLC)**: one folder for all PLCs, or a folder for each.
    """

    def __init__(self, parent: tk.Misc, actions: SetupActions) -> None:
        self.window = window = tk.Toplevel(parent)
        window.title(TITLE)
        window.transient(parent)
        window.minsize(560, 0)
        window.protocol("WM_DELETE_WINDOW", actions.close)
        body = ttk.Frame(window, padding=12)
        body.pack(fill=tk.BOTH, expand=True)

        # -- This PLC
        plc = ttk.LabelFrame(body, labelwidget=_heading(body, "This PLC"), padding=8)
        plc.columnconfigure(1, weight=1)
        _heading(plc, "PLC name").grid(row=0, column=0, sticky=tk.NW)
        self.plc_name_var = tk.StringVar()
        ttk.Label(plc, textvariable=self.plc_name_var, wraplength=_WRAP, justify=tk.LEFT).grid(
            row=0, column=1, sticky=tk.W, padx=(12, 0)
        )
        _heading(plc, "Workspace").grid(row=1, column=0, sticky=tk.NW, pady=(4, 0))
        self.workspace_var = tk.StringVar()
        ttk.Label(plc, textvariable=self.workspace_var, wraplength=_WRAP, justify=tk.LEFT).grid(
            row=1, column=1, sticky=tk.W, padx=(12, 0), pady=(4, 0)
        )
        # The row of buttons for the workspace
        self._actions = actions
        self._known: tuple[str, ...] = ()
        self.workspace_buttons = workspace_buttons = ttk.Frame(plc)
        self.open_button = ttk.Button(
            workspace_buttons, text="Open Folder", command=actions.open_folder
        )
        self.open_button.pack(side=tk.LEFT)
        self.move_button = ttk.Button(
            workspace_buttons, text="Move or Rename...", command=actions.move
        )
        self.move_button.pack(side=tk.LEFT, padx=(8, 0))
        self.switch_button = ttk.Button(
            workspace_buttons, text="Use Another Workspace...", command=self._show_switch_menu
        )
        self.switch_button.pack(side=tk.LEFT, padx=(8, 0))
        self.switch_menu = tk.Menu(window, tearoff=False)
        self.note_var = tk.StringVar()
        self.note_label = ttk.Label(
            plc, textvariable=self.note_var, wraplength=_WRAP, justify=tk.LEFT
        )
        plc.pack(fill=tk.X, pady=(0, 10))

        # -- Set up this PLC
        self.setup_group = setup = ttk.LabelFrame(
            body, labelwidget=_heading(body, "Set up this PLC"), padding=8
        )
        self.add_row = ttk.Frame(setup)
        self.add_button = ttk.Button(self.add_row, command=actions.add)
        self.add_button.pack(side=tk.LEFT)
        self.add_detail_var = tk.StringVar()
        ttk.Label(
            self.add_row, textvariable=self.add_detail_var, wraplength=320, justify=tk.LEFT
        ).pack(side=tk.LEFT, padx=(8, 0))
        self.existing_row = existing = ttk.Frame(setup)
        ttk.Label(existing, text="Use an existing one:").pack(side=tk.LEFT)
        self.known_var = tk.StringVar()
        self.known_combobox = ttk.Combobox(existing, textvariable=self.known_var, state="readonly")
        self.known_combobox.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 0))
        self.known_combobox.bind(
            "<<ComboboxSelected>>", lambda _event: actions.known_selected(self.known_var.get())
        )
        ttk.Button(existing, text="Find Existing...", command=actions.find_existing).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        existing.pack(fill=tk.X, pady=(0, 6))
        other = ttk.Frame(setup)
        ttk.Label(other, text="Or make one somewhere else:").pack(side=tk.LEFT)
        ttk.Button(other, text="Choose Folder...", command=actions.choose_folder).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        other.pack(fill=tk.X)

        # -- Where new workspaces go
        self.where_group = where = ttk.LabelFrame(
            body, labelwidget=_heading(body, "Where new workspaces go (every PLC)"), padding=8
        )
        where.columnconfigure(1, weight=1)
        self.home_var = tk.StringVar()
        self.one_radio = ttk.Radiobutton(
            where,
            text=ONE_FOLDER,
            variable=self.home_var,
            value="one",
            command=lambda: actions.choose_home("one"),
        )
        self.one_radio.grid(row=0, column=0, sticky=tk.W)
        self.home_folder_var = tk.StringVar()
        ttk.Label(where, textvariable=self.home_folder_var, wraplength=280, justify=tk.LEFT).grid(
            row=0, column=1, sticky=tk.W, padx=(8, 0)
        )
        self.change_button = ttk.Button(where, text="Change...", command=actions.change_home_folder)
        self.change_button.grid(row=0, column=2, sticky=tk.E, padx=(8, 0))
        self.each_radio = ttk.Radiobutton(
            where,
            text=EACH_PLC,
            variable=self.home_var,
            value="each",
            command=lambda: actions.choose_home("each"),
        )
        self.each_radio.grid(row=1, column=0, columnspan=3, sticky=tk.W, pady=(4, 0))
        self.home_error_var = tk.StringVar()
        self.home_error_label = ttk.Label(
            where,
            textvariable=self.home_error_var,
            wraplength=_WRAP,
            justify=tk.LEFT,
        )
        where.pack(fill=tk.X, pady=(0, 10))

        buttons = ttk.Frame(body)
        ttk.Button(buttons, text="Close", command=actions.close).pack(side=tk.RIGHT)
        buttons.pack(fill=tk.X)

    def build_switch_menu(self) -> tk.Menu:
        """Fill the menu of Use Another Workspace... and return it.

        It offers the PLC's other known workspaces and Find Existing.... It offers only
        workspaces that exist. To put the workspace in another folder, the user moves it with
        Move or Rename.... Each choice asks before the project switches.
        """
        menu = self.switch_menu
        menu.delete(0, tk.END)
        for path in self._known:
            menu.add_command(
                label=path, command=lambda path=path: self._actions.known_selected(path)
            )
        if self._known:
            menu.add_separator()
        menu.add_command(label="Find Existing...", command=self._actions.find_existing)
        return menu

    def _show_switch_menu(self) -> None:
        menu = self.build_switch_menu()
        button = self.switch_button
        try:
            menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())
        finally:
            menu.grab_release()

    def show(self, view: SetupView) -> None:
        """Show *view* in the window."""
        self._known = view.known
        self.window.title(f"{TITLE} - {view.plc_name}" if view.plc_name else TITLE)
        self.plc_name_var.set(
            view.plc_name or "None. ClickNick asks for one when you set up a workspace."
        )
        if view.workspace is not None:
            self.workspace_var.set(str(view.workspace))
            self.workspace_buttons.grid(row=2, column=1, sticky=tk.W, padx=(12, 0), pady=(4, 0))
        else:
            self.workspace_var.set("None yet. This project uses a temporary workspace.")
            self.workspace_buttons.grid_remove()
        self.note_var.set(view.note)
        if view.note:
            self.note_label.grid(row=3, column=0, columnspan=2, sticky=tk.W, pady=(6, 0))
        else:
            self.note_label.grid_remove()

        if view.workspace is not None:
            self.setup_group.pack_forget()
        else:
            self.setup_group.pack(fill=tk.X, pady=(0, 10), before=self.where_group)
        if view.add_button is not None:
            self.add_button.configure(text=view.add_button)
            self.add_detail_var.set(view.add_detail)
            self.add_row.pack(fill=tk.X, pady=(0, 8), before=self.existing_row)
        else:
            self.add_row.pack_forget()
        self.known_combobox.configure(
            values=list(view.known), state="readonly" if view.known else tk.DISABLED
        )
        # A pick in the list asks at once, and is applied or dropped. The list never shows a
        # pick that waits.
        self.known_var.set("")

        self.home_var.set(view.home_choice)
        self.home_folder_var.set(str(view.home_folder))
        state = tk.DISABLED if view.home_error is not None else tk.NORMAL
        for widget in (self.one_radio, self.each_radio, self.change_button):
            widget.configure(state=state)
        self.home_error_var.set(view.home_error or "")
        if view.home_error is not None:
            self.home_error_label.grid(row=2, column=0, columnspan=3, sticky=tk.W, pady=(6, 0))
        else:
            self.home_error_label.grid_remove()
