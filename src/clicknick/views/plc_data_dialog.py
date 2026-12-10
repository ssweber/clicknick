"""Ask what a PLC data file is, before the Simulator loads it, and save it into the workspace.

The Simulator's **PLC Data...** opens this dialog for a file from outside a durable
workspace. **Save** copies the file into the workspace's ``tests/data/`` with a note beside
it, then loads the copy. **Save and copy prompt for AI** also puts the kind's prompt on the
clipboard. **Load without saving**, Esc or closing the window loads the picked file where it is, without
saving it. ``services/saved_states.py`` holds the file names, the copy, the note and the
prompts.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, ttk

from ..services.saved_states import (
    KINDS,
    READ_FORMAT,
    MachineState,
    file_read_time,
    free_files,
    kind_of,
    parse_read_time,
    prompt_for,
    relative_name,
    save_machine_state,
    slug,
)

TITLE = "Save machine state"


class SaveStateDialog(tk.Toplevel):
    """Asks for the kind, the name, the date read and the note of a PLC data file."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        source: Path,
        workspace: Path,
        plc: str | None,
        on_load: Callable[[Path], None],
        on_copy: Callable[[str], None],
    ) -> None:
        """Build the dialog for the PLC data file *source*.

        *on_load* receives the file that the Simulator loads: the saved copy, or *source*
        when the user closes the dialog. *on_copy* receives the prompt for the clipboard.
        """
        super().__init__(parent)
        self.title(TITLE)
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        self._source = source
        self._workspace = workspace
        self._plc = plc
        self._on_load = on_load
        self._on_copy = on_copy
        self._done = False

        try:
            read = file_read_time(source).strftime(READ_FORMAT)
        except OSError:
            read = ""
        self._kind_var = tk.StringVar(value=KINDS[0].word)
        self._name_var = tk.StringVar()
        self._read_var = tk.StringVar(value=read)
        self._status_var = tk.StringVar()

        body = ttk.Frame(self, padding=12)
        body.pack(fill=tk.BOTH, expand=True)
        body.columnconfigure(1, weight=1)

        ttk.Label(body, text="Kind").grid(row=0, column=0, sticky="w", padx=(0, 12), pady=2)
        kinds = ttk.Frame(body)
        kinds.grid(row=0, column=1, columnspan=2, sticky="w", pady=2)
        for kind in KINDS:
            ttk.Radiobutton(
                kinds, text=kind.label, value=kind.word, variable=self._kind_var,
                command=self._on_kind_changed,
            ).pack(side=tk.LEFT, padx=(0, 12))  # fmt: skip

        ttk.Label(body, text="Name").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=2)
        self._name_entry = ttk.Entry(body, textvariable=self._name_var, width=44)
        self._name_entry.grid(row=1, column=1, columnspan=2, sticky="we", pady=2)

        ttk.Label(body, text="Read on").grid(row=2, column=0, sticky="w", padx=(0, 12), pady=2)
        ttk.Entry(body, textvariable=self._read_var, width=18).grid(
            row=2, column=1, sticky="w", pady=2
        )
        ttk.Label(body, text="from the file's date", foreground="gray").grid(
            row=2, column=2, sticky="w", padx=(6, 0), pady=2
        )

        self._note_label = ttk.Label(body)
        self._note_label.grid(row=3, column=0, columnspan=3, sticky="w", pady=(10, 2))
        self._note = tk.Text(body, width=52, height=6, wrap="word", undo=True)
        self._note.grid(row=4, column=0, columnspan=3, sticky="we")

        self._status = ttk.Label(
            body, textvariable=self._status_var, foreground="gray", wraplength=380
        )
        self._status.grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))

        buttons = ttk.Frame(self, padding=(12, 0, 12, 12))
        buttons.pack(fill=tk.X)
        ttk.Button(buttons, text="Load without saving", command=self.load_without_saving).pack(
            side=tk.RIGHT
        )
        self._prompt_button = ttk.Button(
            buttons, text="Save and copy prompt for AI", command=lambda: self.save(copy=True)
        )
        self._save_button = ttk.Button(buttons, text="Save", command=self.save)
        self._save_button.pack(side=tk.RIGHT, padx=(0, 6))

        self.bind("<Escape>", lambda _e: self.load_without_saving())
        self.protocol("WM_DELETE_WINDOW", self.load_without_saving)
        for var in (self._name_var, self._read_var):
            var.trace_add("write", lambda *_a: self._show_target())

        self._on_kind_changed()
        self._name_entry.focus_set()
        self.grab_set()

    @property
    def offers_prompt(self) -> bool:
        """Whether the dialog shows Save and copy prompt for AI."""
        return bool(self._prompt_button.winfo_manager())

    def _on_kind_changed(self) -> None:
        """Show the chosen kind's note label, and its prompt button if it has a prompt."""
        kind = kind_of(self._kind_var.get())
        self._note_label.configure(text=kind.note_label)
        if kind.prompt is None:
            self._prompt_button.pack_forget()
        elif not self.offers_prompt:
            self._prompt_button.pack(side=tk.RIGHT, before=self._save_button)
        self._show_target()

    def machine_state(self) -> MachineState:
        """Return the machine state that the form describes.

        Raise ValueError to say what is wrong with the read time.
        """
        return MachineState(
            kind=kind_of(self._kind_var.get()),
            name=self._name_var.get().strip(),
            read=parse_read_time(self._read_var.get()),
            note=self._note.get("1.0", "end-1c"),
        )

    def _show_target(self) -> None:
        """Show where a save writes the file, or what the read time needs."""
        try:
            state = self.machine_state()
        except ValueError as exc:
            self._status_var.set(str(exc))
            return
        if not slug(state.name):
            self._status_var.set("")
            return
        target = free_files(self._workspace, state).csv
        self._status_var.set(f"Saves to {relative_name(self._workspace, target)}")

    def save(self, *, copy: bool = False) -> None:
        """Save the file and its note, load the copy, and copy the prompt if *copy* is True.

        If the form is not complete, say what it needs and keep the dialog open.
        """
        try:
            state = self.machine_state()
            files = save_machine_state(self._workspace, self._source, state, plc=self._plc)
        except ValueError as exc:
            self._status_var.set(str(exc))
            self.bell()
            return
        except OSError as exc:
            messagebox.showerror(TITLE, f"Could not save the machine state: {exc}", parent=self)
            return
        prompt = prompt_for(state.kind, self._workspace, files) if copy else None
        self._finish(files.csv)
        if prompt is not None:
            self._on_copy(prompt)

    def load_without_saving(self) -> None:
        """Close the dialog and load the picked file where it is."""
        self._finish(self._source)

    def _finish(self, path: Path) -> None:
        if self._done:
            return
        self._done = True
        self.grab_release()
        self.destroy()
        self._on_load(path)
