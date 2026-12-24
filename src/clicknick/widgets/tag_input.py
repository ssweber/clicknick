"""A box where the user types a nickname or a CLICK address, with autocomplete for nicknames.

It works as the Console's command line does (:mod:`console_input`), but its whole text is one
name. A pick from the list submits the name at once.
"""

from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

from ..services.console_completer import CompletionResult
from .console_input import ConsoleInput

if TYPE_CHECKING:
    from collections.abc import Callable


class _NameCompleter:
    """Completes the whole text as one name. A name with a space needs no quotes here."""

    def complete(
        self, text: str, _cursor: int, tag_provider: Callable[[str], list[str]]
    ) -> CompletionResult:
        return CompletionResult(
            candidates=tag_provider(text.strip()), token_start=0, token_end=len(text)
        )


class TagInput(ConsoleInput):
    """Asks for one nickname or address.

    *on_submit* returns False if it knows no such name. The text then stays, selected, so that
    the user can correct it.
    """

    def _do_submit(self, text: str) -> None:
        if self._on_submit(text):
            self._push_history(text)
            self._set_text("")
        else:
            self._select_all()

    def _accept_completion(self, selected: str) -> None:
        self._dropdown.hide_dropdown()
        self._set_text(selected)
        self._do_submit(selected)

    def _on_tab(self, event: tk.Event) -> str | None:  # type: ignore[type-arg]
        if self._dropdown.is_dropdown_open() and self._dropdown.get_highlighted_item():
            return super()._on_tab(event)
        self._dropdown.hide_dropdown()
        return None  # Tab goes to the next button.

    def _on_escape(self, event: tk.Event) -> str | None:  # type: ignore[type-arg]
        if self._dropdown.is_dropdown_open():
            return super()._on_escape(event)
        return None  # The window's own Esc closes it.

    def _list_all(self) -> None:
        """Fill the list that the arrow button opens."""
        self["values"] = self._tag_provider(self.get().strip())

    def __init__(
        self,
        parent: tk.Widget,
        *,
        tag_provider: Callable[[str], list[str]],
        on_submit: Callable[[str], bool],
        **kwargs,
    ) -> None:
        super().__init__(
            parent,
            completer=_NameCompleter(),  # type: ignore[arg-type]
            tag_provider=tag_provider,
            on_submit=on_submit,  # type: ignore[arg-type]
            **kwargs,
        )
        self.configure(postcommand=self._list_all)
        # The wheel would pick another name from the list, and so ask about it.
        self.bind("<MouseWheel>", lambda _e: "break")
