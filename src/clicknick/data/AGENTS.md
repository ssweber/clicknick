# The address store, Sync and undo

These notes cover `AddressStore` (`data/address_store.py`), its edit sessions, Sync, undo and block
colors. Read the seven rules in the root `AGENTS.md` first. Rules 1 to 5 are about this store. The store's
tests are listed in `tests/AGENTS.md`.

## The three layers

The store keeps three layers:

1. The base layer (`base_state`) is the latest snapshot from the external database. It is the source of
   truth.
2. The overlay layer (`user_overrides`) holds the unsaved edits. It maps each `addr_key` to a read-only
   `{field: value}` that holds only the fields that the user set. It holds no copies of rows and no dirty
   markers.
3. The visible layer (`visible_state`) is the base with the overrides applied. The store computes it.

The base rows and the user's overrides are the inputs. One method, `AddressStore._derive()`, computes
everything else. These are the visible rows, the validation, the dirty fields, the nickname index and the
block colors. It computes them in one fixed order after every change. A change is an edit, an undo, a redo, a
Discard, a save or an external reload.

When the database refreshes, the store updates the base layer and keeps the user's overrides.

## Dirty state

To check for unsaved edits, call `store.is_dirty(addr_key)` or `store.is_field_dirty(addr_key, "nickname")`.
`_derive` first drops each override field that the base already holds. So a field is dirty exactly when it
is in its row's override.

## Edit sessions

1. Code opens an edit session with `AddressStore.edit_session(description)`. Views open most sessions. Some
   services open their own (`nickname_staging`, `comment_upgrade_service`, `system_nickname_service`). So do
   `live/dispatch.py`, `live/tag_commands.py` and the store's own Trim spaces session. A service such as
   `row_service` or `import_service` receives the session from its caller.
2. Whoever holds the session writes each change with `session.set_field(addr_key, field, value)`. The
   session keeps one `MutableRowBuilder` per row. All the changes in one session make one undo frame. Filling
   down 500 rows is one undo step.
3. When the session exits cleanly, the store applies the cascades and freezes the builders into overrides. It
   stores a nickname and an initial value of any type but Text without a space or a tab at either end
   (`trim_entry`). CLICK stores them the same way. A Text initial value keeps its edges. A comment is stored
   as it was set. CLICK 4.00 stores a comment with the spaces that you type at its ends. ClickNick treats a
   tab the same way. A space or a tab at either end of a comment is not a validation error. A line break or
   another control code at either end is one. If the overrides changed, the store pushes an undo frame that
   holds the overrides from before, and it clears redo. Then it runs `_derive()` and notifies the observers. A
   session that changes nothing is not an undo step.
4. If the session exits with an exception, the store commits nothing. If the commit itself fails,
   `_commit_session` restores the overrides and the undo and redo stacks, derives again from them, and
   raises the error again.
5. Every view receives the changed `addr_keys` and refreshes only those rows.

## Cascades

`AddressStore._apply_cascades` runs the cascades when a session commits.

- A Retentive change mirrors across the T/TD or CT/CTD pair.
- A row's block tag can change. The store compares the old tag with the new tag. A change elsewhere in the
  comment does not count. When the tag changes, `_apply_cascades` updates the matching open or close tag, and
  the T/TD or CT/CTD pair of each row whose tag changed. On TD and CTD the block name ends in `_D`.
  `BlockService.matching_tag_comment` and `BlockService.pair_tag_comment` return each new comment, and
  `_apply_cascades` writes it. If the tag was renamed, the new comments rename those tags in place. If the tag
  was deleted, the new comments remove those tags. If the pair has no tag and the tag was added or renamed,
  `pair_tag_comment` appends the new tag to the pair.
- If only a tag's color or kind changes, `matching_tag_comment` leaves the matching open or close tag as it is.
  `pair_tag_comment` writes the new color and kind into the pair's tag. `matching_tag_comment` never changes
  the color or kind of the matching tag. It only renames or removes it.
- A block tag has one separator beside it. `add_block_tag` always puts one space between a comment that is
  not empty and the tag, whatever whitespace the comment ends with. `remove_block_tag` removes the tag and at
  most one separator on the tag's side. That separator is one space if a space is there. Otherwise it is one
  line break, and `\r\n` counts as one. `remove_block_tag` never removes a tab or a second separator. So if
  you add a tag to a valid comment with no `<` and then remove it, you get back the exact comment, the spaces
  at its ends included. A `<` in a comment can confuse the tag parser, and this is a known issue.
  `"Level < 5 <Motor>"` parses as a tag named `5 <Motor`. Add Block, Remove Block, the cascades, Fill Down and
  Import in Block Tag mode all use these two functions.
- Removing a block tag never makes a valid comment invalid at an end. If the comment had no control code at
  either end, and the separator rule would leave one there, `remove_block_tag` strips every code up to 0x20
  from that end, spaces and tabs included. `" <T>\nx"` becomes `"x"`. It makes the test with
  `control_code_edges`, the same test that `validate_comment` makes. A comment that already had a control code
  at an end gets only the separator rule.
- `_apply_cascades` records which fields the caller set before any cascade runs. A cascade never writes one
  of those fields.

## Observers

Call `add_observer(callback)` to listen to the store. The store calls `callback(store, changed_keys)`, where
`changed_keys` (`set[int] | None`) holds the affected `addr_key`s. Before it notifies, the store replaces the
changed rows in the shared unified view. The store logs any exception that an observer raises.

## Sync

`save_all_changes` writes the edits. It raises `RuntimeError` when the data source is read-only. Otherwise,
with no edits, it returns at once. When there are edits and any row has a reportable validation error, it
writes nothing and raises `RuntimeError`. This holds for every caller. For the database, it first reads
SC_.mdb, because CLICK writes that file while it is connected. The store passes the fields of each row's
override to `DataSource.save_changes`. In a row that SC_.mdb holds, Access ODBC and the Jet worker update only
those columns. So a value that CLICK writes to another field between the read and the write stays. A new row is
inserted with every column. After the write, the store sets the base row from `stored_row` for an insert or a
delete. For an update, it sets only the changed fields.

CLICK's ladder paints nicknames from a table in CLICK's memory. CLICK shows the names from a Sync only after that
table reloads, and no window message reloads it. `services/click_redraw.py` forces the reload. It posts CLICK's
File > Import > Nickname (WM_COMMAND 32900, CLICK 2.60-4.00) and presses Cancel in the Open dialog. CLICK reloads
the table when that dialog closes, after Cancel too. Nothing is imported, and SC_.mdb stays as it was. CLICK then
counts the project as changed.

The redraw starts only while CLICK shows its main window alone, enabled and answering. So every window that CLICK
shows after the command comes from the import. The redraw recognises the Open dialog by its three import modes and
its control ids, never by Windows' own strings. Until `OPEN_TIMEOUT` passes, it treats a dialog that does not show
the modes yet as the Open dialog still being built. A window of any other kind fails the redraw. The redraw presses
Cancel only while the Open dialog is the only other window open. If the redraw fails while that is so, it presses
Cancel too. If the user closes the Open dialog before the redraw presses Cancel, the redraw presses nothing and
returns REFRESHED, because CLICK reloads the table either way. The redraw leaves any other window to the user,
including an Open dialog that it did not recognise. It never sets the foreground window.

The tests drive the redraw through a fake `ClickDesktop`. A live check on CLICK 2.60, 3.43, 3.71, 3.92 and
4.00 (2026-11-18) ran the same steps with CLICK active, with another program active and with CLICK minimized.
Each time the ladder showed the names in SC_.mdb, and CLICK showed no other window. SC_.mdb did not change,
and CLICK asked to save the project when it closed. The Open dialog showed 0.15 to 0.26 s after the command
and closed about 0.05 s after Cancel. A minimized CLICK stayed minimized, and the foreground window did not
change.

While the redraw runs, ClickNick shows "Redrawing nicknames in CLICK…" over CLICK's main window
(`views/redraw_splash.py`). For a minimized CLICK, the notice shows where CLICK's window would be restored.
The notice never takes the focus or activates. ClickNick closes it before the status line shows the result.
So it never hides a dialog that the redraw leaves to the user.

`save_all_changes` calls the store's sync listeners (`add_sync_listener`) once it has written rows into the
database. Every Sync path goes through `save_all_changes`: the Address Editor's Sync and Sync and Close, and
Yes to a save prompt. The app's listener calls `ConnectionController.after_sync`. If Tools > Redraw Ladder in
CLICK > Auto on Sync is on (the default), `after_sync` runs the redraw for the connected window off the Tk thread
(`ConnectionController.redraw_nicknames`). A Sync that writes no row calls no listener, so it redraws nothing.
If the setting is off, nothing runs, and the status line tells the user to choose Tools > Redraw Ladder in
CLICK > Now. If a redraw is asked for while one runs, the request waits and runs once, after that redraw ends.
Tools > Redraw Ladder in CLICK > Now works the same way, whatever the setting. A redraw's result and a waiting
request belong to the CLICK window (its hwnd). If another window is connected, or none, ClickNick drops them.
A skipped or failed redraw shows as a status line and never fails the Sync.

The redraw also runs after a Data View save. CLICK keeps an open project's Data Views as .cdv files in its
window's DataView folder. When the user saves in CLICK, CLICK packs into the .ckp the files that the project
already has. CLICK was observed to ignore a .cdv that it had never seen, even after the redraw and a save. A .cdv
that ClickNick writes there does not make CLICK count the project as changed. CLICK was observed to close
without asking to save, and the change was lost. After the redraw, CLICK asked to save, and the saved .ckp held
the bytes that ClickNick wrote. A plain File > Save in CLICK, with no redraw, also packed the changed .cdv.

- The Data View Editor reports to its `DataSession` (`dataview_saved`) the files that it wrote: Save (Save As
  for an untitled Data View), Export, and the close prompts' saves. A Save All reports its files in one call,
  when it ends. A Save All that starts during another one reports its own files. `DataSession` leaves out the
  files in `closed_click_folder`. The app passes the rest to `ConnectionController.after_dataview_save`.
- `after_dataview_save` asks for one redraw (`redraw_nicknames(after_dataview_save=True)`) when a file is in the
  connected window's DataView folder (`click_dataview_folder`). It does not tell a file that CLICK knows from a
  new one. With no window connected, or no file in that folder, it does nothing.
- Tools > Redraw Ladder in CLICK > Auto on Sync covers this redraw too. If the setting is off, nothing runs, and
  the status line tells the user to save the project in CLICK.
- If one of the saved Data Views is open in CLICK, a File > Save in CLICK was observed to write CLICK's own copy
  over ClickNick's file. Closing the Data View in CLICK first kept ClickNick's file. So, whatever the setting,
  `after_dataview_save` then shows one warning for the save command that names every such Data View
  (`_warn_open_in_click`). `detection/dataview_windows.py` finds CLICK's Data View windows (class
  `TfrmDataView`, title `Data View -[<file stem>]`) and compares the stems as Windows compares file names.
- If the redraw shows the names, the status line says that CLICK asks to save its project. It also says that a
  new Data View goes into the project through CLICK's own import. Otherwise it says what to do. A waiting
  request remembers both reasons, a Sync and a Data View save, and the status line names both.
- The save prompts before the data closes can save the Data View Editor's files and then Sync. A redraw
  started by the Data View save would read SC_.mdb before the Sync writes it. So `_close_data` and
  `_open_data` run the prompts inside `ConnectionController.redraws_held`. That block holds every redraw
  request. When the prompts end, after both writes, the held requests become one redraw for the window that is
  still connected. If another redraw is still running then, the request waits for it. ClickNick drops a
  waiting request when it closes or connects to another window.

The first time a redraw after a Sync or a Data View save shows the names, ClickNick shows a message box with an
OK button (`REDRAW_NOTICE` in `connection_controller.py`). It says what the redraw does and how to turn it off.
ClickNick shows it once for each Windows user. It never shows it once the user has set Tools > Redraw Ladder in
CLICK > Auto on Sync.
`AppSettings` (`config.py`) saves the setting and whether the message has shown in
`%LOCALAPPDATA%\ClickNick\settings.json` (`services/settings_file.py`). Each time either value changes, it reads
the file again and writes it with only that value changed. So two ClickNicks that run at once keep each other's
values. A missing or unreadable file counts as never set. The tests point the file at a temp folder
(`tests/conftest.py`).

## Nicknames loaded with an error

`loaded_with_error` marks an X, SC or SD nickname from CLICK that breaks ClickNick's nickname rules. The store
still validates the nickname. While the visible row has the flag, ClickNick reports none of that row's
validation errors (`AddressRow.should_ignore_validation_error`, `has_reportable_error`). One helper,
`_flag_loaded_error`, sets the flag on every base row, on load, reload and Sync alike.

## Trim spaces

One edit session, "Trim spaces" (`_stage_trims`), trims a loaded value that has a space or a tab at either
end. The values are nicknames and the initial values of any type but Text (`trim_entry`). It never trims a
comment. It covers the rows that a load or a read of the data source changed. The file monitor and Sync's
pre-read both read the data source. It also covers every row after a Discard.

- Sync writes the trim.
- An undone trim comes back only when the data source changes that row.
- The session leaves a field that the user edits as it is.
- It trims a nickname flagged `loaded_with_error` too. Once the row shows the trimmed nickname, the flag is
  off. `_validate_row` then skips only the format check for it, so its duplicates are reported
  (`_is_trimmed_loaded_nickname`).
- No SC or SD name in pyclickplc's table has a space or a tab at either end. CLICK generates the X `_IO`
  names. No table lists them, so nothing shows that they have neither at either end.
- Rows that the store reads while a session is open wait until that session ends (`_pending_trims`).

## Undo and redo

- Undo and Redo track only the overlay layer, which is the user's intent. They keep up to `MAX_UNDO_DEPTH`
  (50) frames.
- A successful Sync or Save, or a Discard, clears Undo and Redo, because the frames hold override snapshots
  and not old values. A CLICK save does not clear them.
- When the database comes to match an unsaved field, that field stops being an edit (`_rebase_override`,
  which `_derive` runs).

## Block colors

- The store keeps block colors in `AddressStore.block_colors`, not in `AddressRow`. They are not part of undo
  and redo. Read one with `store.get_block_color(addr_key)`, which returns a color name or None.
- `compute_block_colors` is the one implementation that derives them from the comments (block tags).
- When two blocks share a name, the first definition in address order is valid. ClickNick flags the later
  ones.
