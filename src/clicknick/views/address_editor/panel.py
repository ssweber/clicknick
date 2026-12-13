"""Unified panel widget for editing all PLC addresses.

Uses tksheet for high-performance table display with virtual rows.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING, Any

from pyclickplc.banks import DATA_TYPE_HINTS, NON_EDITABLE_TYPES, DataType
from tksheet import num2alpha

from ...models.address_row import AddressRow
from ...models.validation import trim_entry
from ...services.analysis_service import AnalysisService, filter_stop_notice
from ...services.annotation_service import AnnotationService
from ...services.physical_response import FeedbackType
from ...utils.filters import parse_analysis_prefix, text_matches_filter
from ...utils.rename_helpers import nickname_under
from ...widgets.annotation_dialog import AnnotationDialog
from ...widgets.char_limit_tooltip import CharLimitTooltip
from .panel_constants import (
    COL_COMMENT,
    COL_INIT_VALUE,
    COL_NICKNAME,
    COL_RETENTIVE,
    COL_USED,
)
from .row_styler import AddressRowStyler
from .sheet import AddressEditorSheet
from .view_builder import find_paired_row

if TYPE_CHECKING:
    from ...data.address_store import AddressStore

# Mapping from column index to AddressRow field name for discard operations
COL_TO_FIELD = {
    COL_NICKNAME: "nickname",
    COL_COMMENT: "comment",
    COL_INIT_VALUE: "initial_value",
    COL_RETENTIVE: "retentive",
}


def commit_cell_editor(sheet: Any, focus: Callable[[], object]) -> bool:
    """Turn the text typed in *sheet*'s open cell editor into an edit.

    Return False if the editor is still open afterwards. tksheet commits nothing while the
    application does not have focus, so this function calls *focus* and tries a second time.
    """
    mt = sheet.MT
    if not mt.text_editor.open:
        return True
    mt.mouseclick_outside_editor_or_dropdown_all_canvases()
    if mt.text_editor.open:
        focus()
        mt.mouseclick_outside_editor_or_dropdown_all_canvases()
    return not mt.text_editor.open


class AddressPanel(ttk.Frame):
    """Unified panel for editing all PLC addresses.

    Displays ALL possible addresses across all memory types in a single
    scrollable view, with section boundaries for navigation.
    """

    COL_USED = COL_USED
    COL_NICKNAME = COL_NICKNAME
    COL_COMMENT = COL_COMMENT
    COL_INIT_VALUE = COL_INIT_VALUE
    COL_RETENTIVE = COL_RETENTIVE

    def _toggle_init_ret_columns(self) -> None:
        """Toggle visibility of Init Value and Retentive columns."""
        hide = self.hide_init_ret_var.get()
        columns_to_toggle = {self.COL_INIT_VALUE, self.COL_RETENTIVE}
        if hide:
            self.sheet.hide_columns(columns=columns_to_toggle, data_indexes=True)
        else:
            self.sheet.show_columns(columns=columns_to_toggle)

    def _toggle_used_column(self) -> None:
        """Toggle visibility of Used column."""
        hide = self.hide_used_var.get()
        if hide:
            self.sheet.hide_columns(columns={self.COL_USED}, data_indexes=True)
        else:
            self.sheet.show_columns(columns={self.COL_USED})

    def _get_data_index(self, display_idx: int) -> int | None:
        """Convert display row index to data row index.

        Args:
            display_idx: The row index as displayed in the sheet

        Returns:
            The corresponding index in self.rows, or None if invalid
        """
        try:
            return self.sheet.displayed_row_to_data(display_idx)
        except (IndexError, KeyError):
            return None

    def _save_selection(self) -> None:
        """Save the selected row and its position on screen before the filter changes.

        The row is saved as an index into self.rows, and its position as the number of lines
        below the top visible row.
        """
        selected = self.sheet.get_selected_rows()
        if selected:
            display_idx = min(selected)
            # Use our _displayed_rows list for consistent conversion
            if display_idx < len(self._displayed_rows):
                self._selected_row_idx = self._displayed_rows[display_idx]
                # Save the visual position (row offset from top of visible area)
                try:
                    start_row, end_row = self.sheet.visible_rows
                    self._selected_row_visual_offset = display_idx - start_row
                except (ValueError, TypeError):
                    self._selected_row_visual_offset = 0
            else:
                self._selected_row_idx = None
                self._selected_row_visual_offset = None
        else:
            self._selected_row_idx = None
            self._selected_row_visual_offset = None

    def _scroll_to_row(
        self, display_idx: int, align_top: bool = False, offset: int | None = None
    ) -> None:
        """Scroll to a specific row in the displayed rows.

        Args:
            display_idx: Index of the row in _displayed_rows
            align_top: If True, ensure the row is at the top of the viewport.
                       If False, just ensure it's visible somewhere in the viewport.
            offset: Optional visual offset from the top (if align_top=True).
                    None means row is at the very top, 0 means row is at the top,
                    >0 means row is that many lines down from the top.
        """
        if align_top:
            total_rows = len(self._displayed_rows)
            if total_rows > 0:
                if offset is not None:
                    # Scroll so that the row lands *offset* lines below the top
                    target_top_row = max(0, display_idx - offset)
                    self.sheet.yview_moveto(target_top_row / total_rows)
                else:
                    self.sheet.yview_moveto(display_idx / total_rows)

                self.sheet.see(display_idx, self.COL_NICKNAME)
            self.sheet.select_row(display_idx)
        else:
            self.sheet.see(display_idx, self.COL_NICKNAME)
            self.sheet.select_row(display_idx)

    def _restore_selection(self) -> None:
        """Reselect the saved row after the filter changes, at the same position on screen."""
        if self._selected_row_idx is None:
            return

        try:
            display_idx = self._displayed_rows.index(self._selected_row_idx)

            self.sheet.deselect()
            self.sheet.select_row(display_idx)

            self._scroll_to_row(
                display_idx, align_top=True, offset=self._selected_row_visual_offset
            )
        except ValueError:
            # The filter hides the saved row. Leave the selection as it is.
            pass

    def _resolve_analysis_prefix(self, prefix: str, arg: str | None) -> set[int] | None:
        """Resolve an analysis prefix to a set of addr_keys, or None."""
        if prefix == "tree":
            # tree:Name selects an Outline item. It matches the row whose nickname is Name
            # and the rows whose nicknames continue Name after an underscore.
            if not arg:
                return None
            # The match is case-sensitive, as in Rename.
            return {row.addr_key for row in self.rows if nickname_under(row.nickname, arg)}

        svc = self._get_analysis()
        if svc is None or not svc.is_available:
            return None

        if prefix in ("input", "output", "pivot", "isolated"):
            return svc.get_role_keys(prefix)

        if prefix in ("upstream", "downstream"):
            if not arg:
                return set()
            tag = svc.known_tag(arg)
            if tag is None:
                # The program names a system point by its system tag, not by its nickname.
                point = next(
                    (r for r in self.rows if r.memory_type in ("SC", "SD") and r.nickname == arg),
                    None,
                )
                tag = svc.known_tag(point.display_address) if point is not None else None
            if tag is None:
                return set()
            if prefix == "upstream":
                return svc.get_upstream_keys(tag)
            return svc.get_downstream_keys(tag)

        return None

    def _program_notice(self, prefix: str) -> str:
        """Return the notice for the results of *prefix*, or "" if they need none.

        The filters that read the built program stop at each rung that ClickNick could not
        read, and at each rung that CLICK's Syntax Check refuses (``program_stops``).
        ``tree:`` reads only the nicknames.
        """
        if prefix == "tree":
            return ""
        svc = self._get_analysis()
        if svc is None or not svc.is_available:
            return ""
        return filter_stop_notice(svc.program_stops)

    def _show_program_notice(self, text: str) -> None:
        """Show *text* above the table, or hide the notice if *text* is empty."""
        self.program_notice.config(text=text)
        if text:
            self.program_notice.pack(fill=tk.X, padx=5, pady=(2, 0), before=self.sheet)
        else:
            self.program_notice.pack_forget()

    def _apply_filters(self) -> None:
        """Apply current filter settings using tksheet's display_rows().

        Supports analysis prefixes (input:, output:, upstream:Tag, tree:Nickname, etc.)
        and anchor patterns (^pattern, pattern$, ^pattern$).
        """
        self._save_selection()

        # Text filter only applies when "Filter:" checkbox is enabled
        filter_enabled = self.filter_enabled_var.get()
        raw_filter = self.filter_var.get() if filter_enabled else ""

        prefix_name, prefix_arg, remaining = parse_analysis_prefix(raw_filter)

        analysis_keys: set[int] | None = None
        notice = ""
        if prefix_name is not None:
            analysis_keys = self._resolve_analysis_prefix(prefix_name, prefix_arg)
            notice = self._program_notice(prefix_name)
        self._show_program_notice(notice)

        anchor_start = remaining.startswith("^")
        anchor_end = remaining.endswith("$")
        filter_text = remaining.lower()
        if anchor_start:
            filter_text = filter_text[1:]
        if anchor_end:
            filter_text = filter_text[:-1]

        # Row filter: all, content, changed, errors
        row_filter = self.row_filter_var.get()

        no_filters = not filter_text and row_filter == "all" and analysis_keys is None

        if no_filters:
            self._displayed_rows = list(range(len(self.rows)))
            self.sheet.display_rows("all", redraw=True)
        else:
            self._displayed_rows = []
            for i, row in enumerate(self.rows):
                if analysis_keys is not None and row.addr_key not in analysis_keys:
                    continue

                # Filter by text (matches address, nickname, or comment)
                if filter_text:
                    addr_match = text_matches_filter(
                        row.display_address.lower(), filter_text, anchor_start, anchor_end
                    )
                    nick_match = text_matches_filter(
                        row.nickname.lower(), filter_text, anchor_start, anchor_end
                    )
                    comment_match = text_matches_filter(
                        row.comment.lower(), filter_text, anchor_start, anchor_end
                    )
                    if not (addr_match or nick_match or comment_match):
                        continue

                if row_filter == "content" and row.is_empty:
                    continue
                if row_filter == "changed" and not self._store.is_dirty(row.addr_key):
                    continue
                if row_filter == "errors" and not row.has_reportable_error:
                    continue

                self._displayed_rows.append(i)

            self.sheet.display_rows(rows=self._displayed_rows, all_displayed=False, redraw=True)

        self._restore_selection()

    def _show_stored(self, data_idx: int, col: int, typed: str, stored: str) -> None:
        """Set the cell to *stored* if the user typed something else.

        The caller uses this when the typed text, once trimmed, equals the value that the row
        already holds. If the user types ``"Pump "`` over ``"Pump"``, nothing changes in the
        store, so the store notifies no one. Without this call, the cell would keep the space.
        """
        if typed != stored:
            self.sheet.set_cell_data(data_idx, col, stored)

    def _on_sheet_modified(self, event) -> None:
        """Handle sheet modification events (called AFTER changes are applied).

        This handles all types of modifications including single cell edits,
        paste operations, and bulk edits. The changes have already been
        applied to the sheet at this point.
        """
        # Skip processing if notifications are suppressed (e.g., during load)
        if self._suppress_notifications:
            return

        cells = getattr(event, "cells", None)
        if not cells:
            return

        # tksheet v7 structure: {'table': {(row, col): value}, 'header': {}, 'index': {}}
        table_cells = cells.get("table", {})
        if not table_cells:
            return

        # Use edit_session for proper change tracking, validation, and notification
        with self._store.edit_session("Edit cells") as session:
            for (event_row, col), _old_value in table_cells.items():
                data_idx = event_row

                if data_idx is None or data_idx >= len(self.rows):
                    continue

                address_row = self.rows[data_idx]
                addr_key = address_row.addr_key

                # Get the NEW value from the sheet using data index
                new_value = self.sheet.get_cell_data(data_idx, col)

                if col == self.COL_NICKNAME:
                    new_nickname = new_value if new_value else ""

                    # Skip if the value is unchanged once its edge spaces and tabs are stripped
                    stored = trim_entry("nickname", new_nickname, address_row.data_type)
                    if stored == address_row.nickname:
                        self._show_stored(data_idx, col, new_nickname, address_row.nickname)
                        continue

                    session.set_field(addr_key, "nickname", new_nickname)

                elif col == self.COL_COMMENT:
                    new_comment = new_value if new_value else ""
                    if new_comment == address_row.comment:
                        continue

                    session.set_field(addr_key, "comment", new_comment)

                elif col == self.COL_INIT_VALUE:
                    if not address_row.can_edit_initial_value:
                        continue

                    # Check if row is masked by Retentive (showing "-")
                    paired_row = find_paired_row(address_row, self.rows)
                    effective_retentive = (
                        paired_row.retentive if paired_row else address_row.retentive
                    )
                    if address_row.is_initial_value_masked(effective_retentive):
                        self.sheet.set_cell_data(data_idx, col, "-")
                        continue

                    if address_row.data_type == DataType.BIT:
                        new_init = "1" if bool(new_value) else "0"
                    else:
                        new_init = new_value if new_value else ""

                    # Skip if the value is unchanged once its edge spaces and tabs are stripped
                    stored = trim_entry("initial_value", new_init, address_row.data_type)
                    if stored == address_row.initial_value:
                        self._show_stored(data_idx, col, new_init, address_row.initial_value)
                        continue

                    session.set_field(addr_key, "initial_value", new_init)

                elif col == self.COL_RETENTIVE:
                    if not address_row.can_edit_retentive:
                        continue

                    new_retentive = bool(new_value)

                    # For TD/CTD rows, update the paired T/CT row instead
                    paired_row = find_paired_row(address_row, self.rows)
                    target_row = paired_row if paired_row else address_row
                    target_key = target_row.addr_key

                    if new_retentive == target_row.retentive:
                        continue

                    session.set_field(target_key, "retentive", new_retentive)

        # edit_session exited - validation and notification happened automatically

    def _discard_cell_changes(self) -> None:
        """Discard changes for the currently selected cell(s).

        Each field goes back to its value in base_state.
        """
        selected = self.sheet.get_selected_cells()
        if not selected:
            return

        cells_to_discard: list[tuple[int, str]] = []
        for display_row, col in selected:
            data_idx = self._get_data_index(display_row)
            if data_idx is None:
                continue

            field_name = COL_TO_FIELD.get(self.sheet.MT.datacn(col))
            if not field_name:
                continue

            row = self.rows[data_idx]
            if self._store.is_field_dirty(row.addr_key, field_name):
                cells_to_discard.append((data_idx, field_name))

        if not cells_to_discard:
            return

        with self._store.edit_session("Discard cell changes") as session:
            for data_idx, field_name in cells_to_discard:
                row = self.rows[data_idx]
                addr_key = row.addr_key
                base_row = self._store.base_state.get(addr_key)
                if base_row:
                    base_value = getattr(base_row, field_name)
                    session.set_field(addr_key, field_name, base_value)

    def _discard_row_changes(self) -> None:
        """Discard all changes for the currently selected row(s)."""
        selected = self.sheet.get_selected_rows()
        if not selected:
            return

        rows_to_discard: list[int] = []
        for display_row in selected:
            data_idx = self._get_data_index(display_row)
            if data_idx is None:
                continue

            row = self.rows[data_idx]
            if self._store.is_dirty(row.addr_key):
                rows_to_discard.append(data_idx)

        if not rows_to_discard:
            return

        with self._store.edit_session("Discard row changes") as session:
            for data_idx in rows_to_discard:
                row = self.rows[data_idx]
                addr_key = row.addr_key
                base_row = self._store.base_state.get(addr_key)
                if base_row:
                    for field in ["nickname", "comment", "initial_value", "retentive"]:
                        base_value = getattr(base_row, field)
                        session.set_field(addr_key, field, base_value)

    def _on_edit_annotations(self) -> None:
        """Open annotation editor for the right-clicked comment cell."""
        selected = self.sheet.get_selected_cells()
        if not selected:
            return

        display_row, _col = next(iter(selected))
        data_idx = self._get_data_index(display_row)
        if data_idx is None:
            return

        row = self.rows[data_idx]
        try:
            block_tag_str, current_meta, free_text = AnnotationService.decompose_comment(
                row.comment
            )
        except ValueError as exc:
            # For an old annotation form, pyrung's message asks the user to run Upgrade Project.
            messagebox.showerror("Edit Annotations", str(exc), parent=self.winfo_toplevel())
            return

        feedback: FeedbackType = "bool" if row.data_type == DataType.BIT else "analog"
        dialog = AnnotationDialog(
            self.winfo_toplevel(),
            current_meta,
            free_text,
            block_tag_str,
            feedback=feedback,
            responds=row.data_type != DataType.TXT,
        )
        self.winfo_toplevel().wait_window(dialog)

        if dialog.result is None:
            return

        new_comment = AnnotationService.recompose_comment(block_tag_str, dialog.result, free_text)
        if new_comment == row.comment:
            return

        with self._store.edit_session("Edit annotations") as session:
            session.set_field(row.addr_key, "comment", new_comment)

    def _update_context_menu(
        self, region: str, clicked_row: int | None, clicked_col: int | None
    ) -> None:
        """Update the popup menu based on what was right-clicked.

        `clicked_col` is a data column index, not a displayed one.
        """
        self.sheet.popup_menu_del_command(label="↩ Discard changes")
        self.sheet.popup_menu_del_command(label="Edit Annotations...")

        if region == "table" and clicked_row is not None and clicked_col is not None:
            data_idx = self._get_data_index(clicked_row)
            if data_idx is None:
                return

            field_name = COL_TO_FIELD.get(clicked_col)
            if not field_name:
                return

            row = self.rows[data_idx]

            if self._store.is_field_dirty(row.addr_key, field_name):
                self.sheet.popup_menu_add_command(
                    label="↩ Discard changes",
                    func=self._discard_cell_changes,
                    table_menu=True,
                    index_menu=False,
                    header_menu=False,
                    empty_space_menu=False,
                )

            if clicked_col == COL_COMMENT:
                self.sheet.popup_menu_add_command(
                    label="Edit Annotations...",
                    func=self._on_edit_annotations,
                    table_menu=True,
                    index_menu=False,
                    header_menu=False,
                    empty_space_menu=False,
                )

        elif region == "index" and clicked_row is not None:
            data_idx = self._get_data_index(clicked_row)
            if data_idx is None:
                return

            row = self.rows[data_idx]
            if self._store.is_dirty(row.addr_key):
                self.sheet.popup_menu_add_command(
                    label="↩ Discard changes",
                    func=self._discard_row_changes,
                    table_menu=False,
                    index_menu=True,
                    header_menu=False,
                    empty_space_menu=False,
                )

    def _on_right_click(self, event) -> None:
        """Handle right-click to conditionally update context menu items.

        Runs BEFORE tksheet's handler (via bindtag ordering) so the menu
        is updated before tksheet builds and shows the popup.
        """
        region = self.sheet.identify_region(event)
        clicked_row = self.sheet.identify_row(event)
        clicked_col = self.sheet.identify_column(event)
        if clicked_col is not None:
            clicked_col = self.sheet.MT.datacn(clicked_col)  # hidden columns shift display order
        self._update_context_menu(region, clicked_row, clicked_col)

    def _setup_header_notes(self) -> None:
        """Set up tooltip notes on column headers with hints."""

        self.sheet.note(
            self.sheet.span(num2alpha(self.COL_USED), header=True, table=False),
            note="Used in PLC program",
        )

        self.sheet.note(
            self.sheet.span(num2alpha(self.COL_NICKNAME), header=True, table=False),
            note="Nickname (≤24 chars, unique)",
        )

        init_hints = [
            f"BIT: {DATA_TYPE_HINTS[DataType.BIT]}",
            f"INT: {DATA_TYPE_HINTS[DataType.INT]}",
            f"INT2: {DATA_TYPE_HINTS[DataType.INT2]}",
            f"FLOAT: {DATA_TYPE_HINTS[DataType.FLOAT]}",
            f"HEX: {DATA_TYPE_HINTS[DataType.HEX]}",
            # pyclickplc's TXT hint names cp1252 and the Data View's New Value. This column
            # holds only the initial value.
            "TXT: One character, such as 'A' or 'é'",
        ]
        self.sheet.note(
            self.sheet.span(num2alpha(self.COL_INIT_VALUE), header=True, table=False),
            note="Initial value\n" + "\n".join(init_hints),
        )

        self.sheet.note(
            self.sheet.span(num2alpha(self.COL_RETENTIVE), header=True, table=False),
            note="Retains value across power cycles",
        )

        self.sheet.note(
            self.sheet.span(num2alpha(self.COL_COMMENT), header=True, table=False),
            note="Comment (max 128 chars)",
        )

    def _create_widgets(self) -> None:
        """Create all panel widgets."""
        filter_frame = ttk.Frame(self)
        filter_frame.pack(fill=tk.X, padx=5, pady=2)

        # The checkbutton that turns the text filter on also serves as its "Filter:" label
        self.filter_enabled_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            filter_frame,
            text="Filter:",
            variable=self.filter_enabled_var,
            command=self._apply_filters,
        ).pack(side=tk.LEFT)

        self.filter_var = tk.StringVar()
        self.filter_entry = ttk.Entry(filter_frame, textvariable=self.filter_var, width=15)
        self.filter_entry.pack(side=tk.LEFT, padx=(5, 0))
        self.filter_var.trace_add("write", lambda *_: self._apply_filters())

        ttk.Separator(filter_frame, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=10)

        ttk.Label(filter_frame, text="Show:").pack(side=tk.LEFT)
        self.row_filter_var = tk.StringVar(value="all")
        for value, text in [
            ("all", "All"),
            ("content", "Content"),
            ("changed", "Changed"),
            ("errors", "Errors"),
        ]:
            ttk.Radiobutton(
                filter_frame,
                text=text,
                value=value,
                variable=self.row_filter_var,
                command=self._apply_filters,
            ).pack(side=tk.LEFT, padx=(3, 0))

        ttk.Label(filter_frame, text="Columns:", font=("TkDefaultFont", 10, "bold")).pack(
            side=tk.LEFT, padx=(20, 0)
        )

        self.hide_used_var = tk.BooleanVar(value=False)  # shown by default
        ttk.Checkbutton(
            filter_frame,
            text="Hide Used",
            variable=self.hide_used_var,
            command=self._toggle_used_column,
        ).pack(side=tk.LEFT, padx=(5, 0))

        self.hide_init_ret_var = tk.BooleanVar(value=True)  # Hidden by default
        ttk.Checkbutton(
            filter_frame,
            text="Hide Initial Value/Retentive",
            variable=self.hide_init_ret_var,
            command=self._toggle_init_ret_columns,
        ).pack(side=tk.LEFT, padx=(5, 0))

        # Packed above the table only while a filter that reads the program needs it
        self.program_notice = ttk.Label(self, foreground="#CC6600", wraplength=760)

        # Table (tksheet) - Address is shown in row index for row selection
        self.sheet = AddressEditorSheet(
            self,
            headers=["Used", "Nickname", "Comment", "Init Value", "Ret"],
            show_row_index=True,
            index_align="w",
            height=400,
            width=800,
            note_corners=True,  # Enable note indicators
        )
        self.sheet.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        CharLimitTooltip(
            sheet=self.sheet, char_limits={self.COL_NICKNAME: 24, self.COL_COMMENT: 128}
        )

        # Configure notes to behave like tooltips
        self.sheet.set_options(
            tooltip_hover_delay=300,  # Appears in 300ms instead of 1200ms
            tooltip_width=300,  # Wider to prevent horizontal scrolling
            tooltip_height=100,  # Height to fit a few lines without scrolling
        )

        # Enable standard bindings for editing, but disable unwanted ones
        self.sheet.enable_bindings()
        # Change Find/Replace binding from Ctrl+H to Ctrl+R
        self.sheet.set_options(toggle_replace_bindings=["<Control-r>", "<Control-R>"])
        # Turn off drag and drop, the right-click inserts and deletes, sorting and tksheet's undo
        self.sheet.disable_bindings(
            "column_drag_and_drop",
            "row_drag_and_drop",
            "rc_select_column",
            "rc_insert_column",
            "rc_delete_column",
            "rc_insert_row",
            "rc_delete_row",
            "sort_cells",
            "sort_row",
            "sort_column",
            "sort_rows",
            "sort_columns",
            "undo",
        )
        # Unbind Ctrl+Space from sheet - we use it for filter toggle at window level
        self.sheet.unbind("<Control-space>")

        # Show or hide the "Discard changes" and "Edit Annotations..." items before each menu
        self.sheet.add_begin_right_click(self._on_right_click)

        # The address is in the row index, so it has no column
        self.sheet.set_column_widths([40, 200, 400, 90, 50])
        self.sheet.row_index(70)  # Set row index width
        self.sheet.readonly_columns([self.COL_USED])

        self._setup_header_notes()

        # tksheet fires <<SheetModified>> after it has applied the edit
        self.sheet.bind("<<SheetModified>>", self._on_sheet_modified)

        self._toggle_used_column()
        self._toggle_init_ret_columns()  # hidden by default

        footer = ttk.Frame(self)
        footer.pack(fill=tk.X, padx=5, pady=(2, 5))

        self.status_label = ttk.Label(footer, text="Rows shown: 0 | Changed: 0 | Errors: 0")
        self.status_label.pack(side=tk.LEFT)

    def __init__(
        self,
        parent: tk.Widget,
        store: AddressStore,
        section_boundaries: dict[str, int] | None = None,
        get_analysis_service: Callable[[], AnalysisService | None] = lambda: None,
    ):
        """Initialize the unified address panel.

        Args:
            parent: Parent widget
            store: AddressStore instance for data management
            section_boundaries: Maps type_key to starting row index for navigation.
            get_analysis_service: A callable that returns the connection's AnalysisService,
                or None if there is none. It is used for program-analysis filter prefixes.
        """
        super().__init__(parent)

        self._store = store
        self.section_boundaries = section_boundaries or {}
        self._get_analysis = get_analysis_service

        self.rows: list[AddressRow] = []
        self._displayed_rows: list[int] = []  # Data indices of currently displayed rows

        # Flag to suppress change notifications during programmatic updates
        self._suppress_notifications = False

        # Track selected row for filter changes (actual row index in self.rows)
        self._selected_row_idx: int | None = None
        self._selected_row_visual_offset = None

        # initialize_from_view() creates the styler once self.rows is set
        self._styler: AddressRowStyler | None = None

        self._create_widgets()

    def _update_status(self) -> None:
        """Count the rows that the filter shows, and those of them that changed or have errors."""
        shown = [self.rows[idx] for idx in self._displayed_rows]
        changed = sum(1 for row in shown if self._store.is_dirty(row.addr_key))
        errors = sum(1 for row in shown if row.has_reportable_error)

        self.status_label.config(
            text=f"Rows shown: {len(shown)} | Changed: {changed} | Errors: {errors}"
        )

    def _refresh_display(self, modified_rows: set[int] | None = None) -> None:
        """Refresh styling and status.

        Args:
            modified_rows: If provided, only refresh styling for these data indices.
                           If None, performs full refresh (dehighlight_all + re-apply all).
        """
        if self._styler:
            if modified_rows is not None:
                self._styler.update_rows_styling(modified_rows)
            else:
                # Full refresh (for filter changes, etc.)
                self._styler.apply_all_styling()
        # Defer status update to avoid blocking the edit (iterates all rows)
        self.after_idle(self._update_status)
        # Use set_refresh_timer() instead of redraw() to prevent multiple redraws
        # and ensure proper refresh after set_cell_data() calls
        self.sheet.set_refresh_timer()

    def _build_row_display_data(self, row: AddressRow) -> list:
        """Build display data array for a single row.

        Args:
            row: The AddressRow to build display data for

        Returns:
            List of display values for the row's columns
        """

        used_display = "\u2713" if row.used else ""

        # The Init Value cell shows "-", a checkbox (a bool) or text
        paired_row = find_paired_row(row, self.rows)
        effective_retentive = paired_row.retentive if paired_row else row.retentive

        # Show "-" when Retentive is on, except on types whose initial value cannot be edited
        if effective_retentive and row.memory_type not in NON_EDITABLE_TYPES:
            init_value_display = "-"
        else:
            # For BIT types, return bool so tksheet knows to check/uncheck the checkbox
            if row.data_type == DataType.BIT:
                init_value_display = row.initial_value == "1"
            else:
                init_value_display = row.initial_value

        # Retentive: TD/CTD rows share retentive with their paired T/CT row
        retentive_display = effective_retentive

        return [
            used_display,
            row.nickname,
            row.comment,
            init_value_display,
            retentive_display,  # Boolean for checkbox
        ]

    def _update_row_display(self, data_idx: int) -> None:
        """Update display data for a single row after changes.

        Args:
            data_idx: Index into self.rows (data index, not display index)
        """
        row = self.rows[data_idx]
        display_data = self._build_row_display_data(row)

        for col, value in enumerate(display_data):
            # Special handling for Init Value to switch between Checkbox and Text
            if col == self.COL_INIT_VALUE:
                # Always attempt to delete existing checkbox in this cell to ensure clean state
                self.sheet.delete_checkbox(data_idx, col)

                if value == "-":
                    self.sheet.set_cell_data(data_idx, col, value)
                elif row.data_type == DataType.BIT:
                    is_checked = value is True
                    state = "normal" if row.can_edit_initial_value else "readonly"
                    self.sheet.create_checkbox(
                        r=data_idx,
                        c=col,
                        checked=is_checked,
                        state=state,
                        text="",
                    )
                    # Also set the data model to the boolean value
                    self.sheet.set_cell_data(data_idx, col, is_checked)
                else:
                    self.sheet.set_cell_data(data_idx, col, value)
            else:
                self.sheet.set_cell_data(data_idx, col, value)

    def _keys_to_indices(self, addr_keys: set[int]) -> set[int]:
        """Convert address keys to row indices in this panel.

        Args:
            addr_keys: Set of address keys

        Returns:
            Set of row indices in self.rows
        """
        indices = set()
        for i, row in enumerate(self.rows):
            if row.addr_key in addr_keys:
                indices.add(i)
        return indices

    def commit_open_cell_editor(self) -> bool:
        """Turn the text typed in an open cell editor into an edit.

        Return False if the editor is still open afterwards.
        """
        return commit_cell_editor(self.sheet, self.winfo_toplevel().focus_force)

    def show_rows(self, row_filter: str) -> None:
        """Show the rows that *row_filter* picks ("all", "content", "changed" or "errors").

        The text filter still applies. Setting ``row_filter_var`` alone filters nothing, because
        the filter runs when the user clicks a Show button.
        """
        self.row_filter_var.set(row_filter)
        self._apply_filters()

    def toggle_filter_enabled(self, enabled: bool) -> None:
        """Toggle filter enabled state.

        Args:
            enabled: True to enable filtering, False to disable (show all rows)
        """
        self.filter_enabled_var.set(enabled)
        self._apply_filters()

    def scroll_to_section(self, type_key: str) -> bool:
        """Scroll to the start of a memory type section.

        Args:
            type_key: The memory type key (e.g., "X", "T/TD", "DS")

        Returns:
            True if section was found and scrolled to, False otherwise
        """
        if type_key not in self.section_boundaries:
            return False

        row_idx = self.section_boundaries[type_key]

        if row_idx in self._displayed_rows:
            display_idx = self._displayed_rows.index(row_idx)
        else:
            # Row is filtered out - find the first visible row in this section
            # by checking which displayed rows fall in this section's range
            next_section_start = None
            for _other_key, other_idx in self.section_boundaries.items():
                if other_idx > row_idx and (
                    next_section_start is None or other_idx < next_section_start
                ):
                    next_section_start = other_idx

            # Find first displayed row in range [row_idx, next_section_start)
            for i, disp_row_idx in enumerate(self._displayed_rows):
                if disp_row_idx >= row_idx:
                    if next_section_start is None or disp_row_idx < next_section_start:
                        display_idx = i
                        break
            else:
                # No visible rows in this section
                return False

        self._scroll_to_row(display_idx, align_top=True)
        return True

    def _populate_sheet_data(self) -> None:
        """Populate sheet with ALL row data (called once at load time).

        This sets up the full dataset and creates cell-specific checkboxes.
        """
        data = [self._build_row_display_data(row) for row in self.rows]

        self.sheet.set_sheet_data(data, reset_col_positions=False)
        self.sheet.set_index_data([row.display_address for row in self.rows])

        for data_idx, row in enumerate(self.rows):
            self.sheet.create_checkbox(
                r=data_idx,
                c=self.COL_RETENTIVE,
                checked=row.retentive,
                state="normal" if row.can_edit_retentive else "readonly",
                text="",
            )
            if row.data_type == DataType.BIT:
                init_val = data[data_idx][self.COL_INIT_VALUE]
                if init_val != "-":
                    self.sheet.create_checkbox(
                        r=data_idx,
                        c=self.COL_INIT_VALUE,
                        checked=(init_val is True),
                        state="normal" if row.can_edit_initial_value else "readonly",
                        text="",
                    )
            # Make read-only the cells whose edits _on_sheet_modified ignores
            if not row.can_edit_retentive:
                self.sheet.readonly_cells(data_idx, self.COL_RETENTIVE)
            if not row.can_edit_initial_value:
                self.sheet.readonly_cells(data_idx, self.COL_INIT_VALUE)

    def initialize_from_view(self, rows: list):
        """Initialize the panel with row data and set up styling.

        The store validates the rows when it loads them, so they are already validated
        when this is called.
        """
        self.rows = rows

        self._populate_sheet_data()
        self._apply_filters()

        self._styler = AddressRowStyler(
            sheet=self.sheet,
            store=self._store,
            get_rows=lambda: self.rows,
        )

        self._refresh_display()

    def refresh_from_external(self) -> None:
        """Refresh all row displays after external data changes.

        Call this when AddressRow objects have been updated externally
        to sync the sheet's cell data.

        The store validates rows itself, so this method only refreshes the display.
        """
        for data_idx in range(len(self.rows)):
            self._update_row_display(data_idx)

        self._refresh_display()

    def refresh_targeted(self, addr_keys: set[int]) -> None:
        """Refresh only specific rows after external data changes.

        More efficient than refresh_from_external() when only a few rows changed.
        The window calls it when the store reports which rows changed.

        Args:
            addr_keys: Set of address keys that changed
        """
        if not addr_keys:
            return

        # self.rows is the store's unified view list. The store refreshes it from
        # visible_state before it notifies observers.

        row_indices = self._keys_to_indices(addr_keys)

        if not row_indices:
            return

        for data_idx in row_indices:
            self._update_row_display(data_idx)

        # Refresh styling for the affected rows only. The store has already validated them.
        self._refresh_display(modified_rows=row_indices)

    def get_dirty_rows(self) -> list[AddressRow]:
        """Get all rows that have been modified."""
        return [row for row in self.rows if self._store.is_dirty(row.addr_key)]

    def has_errors(self) -> bool:
        """Check if any rows have validation errors."""
        return any(row.has_reportable_error for row in self.rows)

    def _highlight_row(self, data_idx: int, duration_ms: int = 1500) -> None:
        """Temporarily highlight a row to draw user attention.

        Args:
            data_idx: The data index of the row to highlight
            duration_ms: How long to show the highlight in milliseconds
        """
        if self._styler:
            self._styler.highlight_row_temporary(
                data_idx=data_idx,
                duration_ms=duration_ms,
                after_func=self.after,
            )

    def scroll_to_address(
        self, address: int, memory_type: str | None = None, align_top: bool = False
    ) -> bool:
        """Scroll to show a specific address.

        Args:
            address: The address number to scroll to
            memory_type: Memory type to match (e.g., "X", "DS"). If None, matches first row.
            align_top: If True, ensure the address is at the top of the viewport.
                       If False (default), just ensure it's visible somewhere in the viewport.

        Returns:
            True if address was found and scrolled to
        """
        row_idx = None
        if memory_type:
            for i, row in enumerate(self.rows):
                if row.address == address and row.memory_type == memory_type:
                    row_idx = i
                    break

        if row_idx is None:
            # Try without type match (search all rows)
            for i, row in enumerate(self.rows):
                if row.address == address:
                    row_idx = i
                    break

        if row_idx is None:
            return False

        # If the filters hide the row, clear them
        if row_idx not in self._displayed_rows:
            self.filter_var.set("")
            self.row_filter_var.set("all")
            self._apply_filters()

        try:
            display_idx = self._displayed_rows.index(row_idx)

            self._scroll_to_row(display_idx, align_top=align_top)

            # Highlight the row briefly to show the user where it is
            self._highlight_row(row_idx)
            return True
        except ValueError:
            return False
