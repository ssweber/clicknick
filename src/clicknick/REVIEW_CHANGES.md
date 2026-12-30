# Review Changes

These notes cover Review Changes (`views/review_changes_window.py`) and the services that it uses
(`services/rung_diff.py`, `services/click_snapshot.py`, `services/nickname_staging.py`). They also cover the
strip on CLICK's ladder grid (`views/click_strip.py`, `services/review_strip.py`,
`detection/ladder_grid.py`). Views are passive
(rule 4 in the root `AGENTS.md`). The notes for the other windows in this folder are elsewhere. The table at
the end of the root `AGENTS.md` names the file for each one.

## Rule

ClickNick never writes another folder's `nicknames.csv` to CLICK's database directly. **Stage nicknames**
stages them in the store instead.

## The window

- Review Changes is the one window for getting ladder into CLICK. **Ladder > Compare with > Folder** opens it
  on any folder of ladder CSVs. The Workspace's **Review Changes** and `clicknick-cli rung apply` open it on the
  workspace's `csv_output/`. The app keeps one window per folder, and it reloads the window when the folder is
  shown again.
- `rung apply` writes `csv_output/` with the workspace's `project_to_csv.py`, which `_export_worker` runs.
  While an export runs, `_run_export` moves `csv_output/rung_sources.json` and `csv_output/source_state.json`
  aside. If the export fails, it moves them back. If it succeeds, it records in `source_state.json` the hash of
  each file in `src/plc`, as it read them before the export ran, and the hash of the `rung_sources.json` that
  the export wrote. `rung list <file>` runs no export. It numbers the rungs from the last export's
  `rung_sources.json` if `src/plc` and the manifest still match that record. Otherwise it reads the `# Rn`
  markers. It says so in a note, unless `src/plc` is as ClickNick generated it, because the markers are right
  then.
  pyrung's export refuses `undecoded()`. The worker then names CLICK's program and rung for each call
  (`export_stop_refusal`). Its text never tells the user to delete the call, because the whole paste of that
  program would then delete the rung in CLICK. pyrung's export writes an `as_drawn()` rung back with the rows
  that CLICK saved, so an unchanged one compares equal and is never offered. pyrung still refuses such a rung
  for a fault that is not in its wiring, such as a comment that is too long. That refusal passes through
  with pyrung's text.
- The window is not modal, because the Address Editor's Sync is part of the same workflow.

## Where the proposal comes from

- A window's `ProposalSource` says where its proposal comes from ("from workspace", "from <folder>"). That text
  appears in the title and in the diff's `+++` header.
- The source also decides what starts out taken. Differences are always taken. The folder's nicknames, and
  deleting programs that are only in CLICK, are taken unless the source is a copy of another PLC
  (`takes_nicknames`, `deletes_only_in_click`). The window keeps the user's choices as they differ from those
  defaults (`_flipped_in_click`).
- When the window is shown as another source, it resets only those two choices. A deletion marked done stays
  done. Skips and what was pasted stay too, because they are about what CLICK holds.
- The caller gives the source (`_show_review_changes(source=)`). The default is `ProposalSource.of`.
- **Compare with > Other CLICK window** lists the CLICK windows other than the connected one. When you pick
  one, ClickNick copies its last save and its database's nicknames into
  `%LOCALAPPDATA%/ClickNick/compare/CLICK (hwnd)/` (`services/click_snapshot.py`). It replaces that folder whole
  each time. It shows the folder as `ProposalSource.other_click`. **↻ Refresh from <project>** copies it again
  (`refresh_source`).
- Each refresh of the window list, startup included, deletes the copies of windows that are not in the list.
  It keeps a copy that is, or holds, a folder that an open Review Changes window shows
  (`remove_stale_snapshots`).

## The comparison

- `services/rung_diff.py` is the one comparison of a CSV bundle with CLICK's last save (`csv/`). It finds which
  programs differ, which rungs differ, and the diff text. It compares rungs by `compare_key`. The window
  calls the same function wherever it asks whether two rungs are the same. The diff text shows the rungs
  that differ as pyrung source. The panes show that text as the tooltip of each drawn rung. Pyrung source
  plays no part in the comparison.
- `compare_key` compares the fields that laddercodec's `Rung ==` compares, except a Math formula, some hex
  constants and, if the option is on, comment spacing. A Math formula compares as pyrung's parse of it
  (`parse_click_formula`) and as its tokens without brackets. The parse groups the formula so that it gives
  the value that CLICK stores. So `DS1 + DS2 * 3` and
  `DS1 + ( DS2 * 3 )` are the same rung, and `DS1 - DS2 + DS3` and `DS1 - ( DS2 + DS3 )` are not. Brackets
  are the only difference in a formula that the comparison ignores. Each constant compares as the
  formula holds it, so `DS1 / 2` and `DS1 / 2.0` differ.
- The parse returns None when the value that CLICK stores could depend on an order of two operators that no
  test on a real CLICK has settled. ClickNick then compares the formula as its text. It does the same when
  the parse raises ValueError. pyrung owns the lists that decide when the parse returns None, in
  `pyrung/click/codegen/formula.py`. Do not widen them from ClickNick, and do not call
  `parse_with_unconfirmed_pairs`.
- Leading zeros of a hex constant do not count in a Compare contact or in a Copy into DH, including a pointer
  such as `DH[DS1]`. They count everywhere else. A PLC was observed to treat `0h` and `0000h` the same in an
  `==` Compare and in a Copy into a direct DH address. The other operators and the pointer are assumed.
- **Ignore comment spacing** (`ignore_spacing`) is on when the window opens (`IGNORE_COMMENT_SPACING`) and is not
  saved. `_comment_without_spacing` says what spacing is. `rung apply` always uses the setting that the window
  opens with. If only spacing differs in what the command names, `rung apply` replies "(no changes)" with a
  note. It still opens the window, because the user can turn the option off only there. The window checks a
  CLICK save under its own setting.
- Comment spacing always counts in a program that ClickNick cannot fully read in CLICK (`compare_rungs`). The
  whole paste of that program writes every comment as the folder has it. So each comment whose spacing it
  changes must be a difference.
- A flip starts the review over (`_on_ignore_spacing`). It compares the same rungs again (`recompare`) and reads
  no file. It clears the skips, the other choices, the reviewed marks and the done marks, and moves nothing from
  one setting to the other. Rungs that were asked for by number count as skips of the rest, so a flip clears
  them too. A request for rungs that still waits for a comparison stays (`_selection`). If there are skips,
  other choices or done marks, the window asks first.
- While a copied step waits for Next, `_sync_options` greys out every Options entry when the menu opens. A
  flip is refused, with a message, while CLICK may hold unsaved pastes or a step or copy is under way
  (`_flip_refusal`). The option keeps its old setting until the flip happens, because a CLICK save can be
  compared while the question is open.
- pyrung source does not show all spacing. The card's `_spacing_note` names each rung whose paste changes the
  spacing of CLICK's comment, by the number that CLICK shows after the paste (`respaced_comments`). For
  `rung apply`, `render_diff` adds a line that starts with a backslash for each. `_respaced` matches the comments
  one to one, so two comments with the same text do not hide each other. When it cannot tell which of CLICK's
  comments a rung replaces, it counts the rung.
- `ProgramChange.merged` returns CLICK's rungs for each run of equal rungs. A whole paste then writes CLICK's
  own text there: its formulas, hex constants and comments. The exception is a program that ClickNick cannot
  fully read in CLICK, which is pasted as the folder has it. A step pastes the folder's rungs of a
  difference. If such a rung also holds a formula that the parse calls equal to CLICK's, the step writes the
  folder's text of that formula.
- ClickNick reads the folder once (`load_bundle`) and compares and copies from memory. A CLICK save generates
  the workspace again and deletes `csv_output/`, and the window must still know whether what it pasted landed.
- Given the workspace source (`source_dir`), each rung's tooltip in the panes shows that source, read from the
  exporter's `rung_sources.json`. There is no nicknames step. The workspace has a Tags row instead (see
  "The Tags row").
- For any other folder, ClickNick converts its CSVs with pyrung to get the tooltips' source. When pyrung
  refuses the conversion, the panes say why (`BundleSources.error`).
- ClickNick reads that folder's `nicknames.csv` with the reader that pyrung uses (pyclickplc's `read_csv`,
  through `CsvDataSource`). So staging refuses a bad Address, a bad Data Type or an extra cell too. A nickname
  used twice loads, and the store flags it, though pyrung refuses the file.

## The card and the panes

- `_step_card` describes the current step as a `StepCard`: a title, notes and numbered lines. `_toolbar_card` adds
  what the top of the card shows: the mark of the Ctrl+C check (`check`), one short line (`status`), the step's
  kind and whether a note asks the user to decide. `StepCardView` draws a bold heading line over the panes.
  Its `foot`, which the window packs under the panes, holds the full card over one toolbar. So the step's
  buttons are at the bottom right, as in ClickNick's other windows, and the card's lines sit just above them.
- The heading line holds the mark, the file and step ("main.csv, step 1 of 3"), the title or `status`, and the
  progress at the right end. The file and step show only when the whole title still fits. After a check, the
  line shows `short_check_text`, and the full card keeps the whole message.
- The toolbar holds, from the left, the window's short labels (`info_row`), which take the free width. At the
  right end, together, it holds the window's ◀ ▶ and Copy Diff (`tools`), "N notes", the lines' buttons and
  Steps ▴. Neither row changes height, and the mark is always in the same place. If the toolbar
  is too narrow, it hides its `spare` buttons (Copy Diff). The right-click menu on a rung still copies.
- The main button is a blue `tk.Button`, because the Windows ttk theme cannot color a button. It is the first
  enabled button of a current line, else the first enabled button (`_main_line`). The others are ttk buttons.
- The full card shows (`_card_open`):
  1. at the step where the user clicked "N notes" (`_card_opened_at`). This button saves no choice;
  2. else when a note asks the user to decide, unless the user closed the card at this step;
  3. else as the user last chose, with Steps ▴ or F1 (`full_card` in `guided-paste.json`);
  4. else at every step that has a kind.

  A check's result never opens or closes it. In a low window, `_fit_card` keeps it closed unless the user opened
  it at this step. A window is low when the card leaves the panes less than `RungPanesView.wanted()`: the
  changed rows and the bars, each row as tall as its taller side. `_card_kept` holds its height while the step,
  the window size and the notice stay the same, so the message of a check never moves the panes. The title and
  the lines are never cut. Only the notes shrink, and they scroll.
- `_save_preferences` reads `guided-paste.json` and writes it back with the new values, so each choice keeps the
  others.
- If the panes show another row or difference than the current step, the window shows `_look_card` instead. That
  card has no Load rungs and no Next, so the user cannot click either while the panes show another step. The
  strip on CLICK's ladder grid hides then too.
- A rung number on the card, in a pane heading or beside a rung is the number that CLICK shows when the user
  reaches the step. A rung that CLICK has no number for shows none. A note that counts rungs of CLICK's last save
  says so when CLICK may hold pastes. The refusals for a folder that holds an empty rung or an UNDECODED marker
  also name the folder's own rungs, and say "in this folder".
- `difference_panes` and `program_panes` in `services/rung_diff.py` return the rows of the two panes
  (`RungPanes.rows`). A `PaneRow` holds what each side shows at the same height: the same unchanged rung on both
  sides, or the rungs that go across from the rungs that arrive. Each rung has its number and whether it goes away,
  is new or is unchanged. `RungPanes.now` and `RungPanes.after` list each side's rungs. `RungPanesView` is the
  only code that draws them.
- Each pane draws its rungs as CLICK draws them. `lay_out_rung` in `ladder/drawing.py` lays out each rung, and
  `paint` in `widgets/rung_canvas.py` turns the layout into items on a Tk Canvas. The view lays out every rung
  when it draws the panes, so it knows each rung's height. It paints a row's items only when the row comes
  near the view (`_Pane.paint`). So a program of 600 rungs opens in about 1 s.
- `rung_diff` marks the cells that differ in a pair of rungs (`ShownRung.marks`, a `CellMarks`). The drawing
  puts a darker red behind each marked cell in the left pane, and a darker green in the right pane. A marked
  contact fills its cell, and a marked wire gets a band along it (`ladder/AGENTS.md`). The pale
  red or green behind the whole rung comes from the pane.
- A cell is marked only if `compare_key` counts the change (`cell_marks`). So brackets in a Math formula and the
  leading zeros of a hex constant mark nothing. A contact or instruction that only one rung has is marked only in
  that rung, because the empty cell across from it has nothing to show. A changed comment is marked too, unless
  only its spacing changed and **Ignore comment spacing** is on.
- If both rungs have a box of the same type in a row, only the values that changed are marked, on both sides
  (`_changed_values`). A Timer whose setpoint goes from 500 to 750 marks 500 on the left and 750 on the right.
  A field counts as changed only if putting the other side's value into it changes `_instruction_key`. So
  brackets and hex zeros mark nothing here either. The whole instruction is marked instead in these cases:
  - The two instructions differ in type, or either one is not a box, such as a coil.
  - The row is in only one rung.
  - A changed field is not shown as one value in both boxes. A Math formula, a Timer's kind and a one-shot
    are such fields.
  - No single field counts as changed, though the two instructions differ.

  A changed contact still fills its whole cell.
- The pyrung text of a rung (`ShownRung.text`) shows in a tooltip when the pointer rests on the rung
  (`_RungTip`). Under the code, the tooltip lists the whole text of each name that the drawing cut or
  wrapped (`_in_full`). A right-click on a rung opens a menu that copies the text (`_Pane._open_menu`).
- **Copy Diff**, next to "Difference 1 of 2", copies the difference as markdown (`difference_markdown` in
  `services/rung_diff.py`). While the panes show a program copied whole, the button copies every difference
  of it whose `_copy_state` is "differs", under one heading (`heading=False` after the first). On a rung of a
  difference, the right-click menu has **Copy this difference** too, which copies only that one.
  The menu calls the window through `on_copy_difference`. It shows the item only if `can_copy_difference`
  says yes. The button and the menu follow the same rule (`_copy_state`), also for a program that only
  CLICK has.
- `_copy_state` decides which differences can be copied:
  - A difference that CLICK does not have yet can be copied.
  - A skipped difference can be copied too. The line that says what changes starts with "You left this
    difference out:".
  - A pasted difference cannot. Neither can a difference of a done program, or a program that only CLICK
    has and that CLICK keeps.
- Copy builds its own panes with `difference_panes`, with the difference not skipped. The unchanged rungs
  next to the difference are the text's context. Rungs that the user brought into view with a bar such as
  "▲ 5 more" are left out. The text stays the same however many rungs the panes show. The text goes through
  `_put_on_clipboard`. The tests replace that method, and never touch the real clipboard.
- The two panes sit side by side. A row is as tall as its taller side, and grey (`filler`) fills the rest of
  the shorter side. So each rung sits across from its place on the other side.
- The headings (`headings`) and the panes (`_sides`) are in two frames with the same three columns: one for each
  pane, then the up and down scroll bar. The two pane columns are always the same width (`_even_out`). One
  sideways scroll bar runs under both panes.
- The panes scroll together. The view keeps one place up and down (`_y`) and one place sideways (`_x`).
  `move_to` and `_move_sideways` move every canvas of both panes to that place. Each new difference or step
  starts at the left (`show`). If the first marked cell of the difference is then out of view to the right, both
  panes scroll sideways until it is in view (`_show_first_change`). Up to one cell stays in view left of it.
- Each pane has a gutter at its left. The gutter is a second Canvas that scrolls up and down with the rungs but
  never sideways. It holds the rung numbers, the - and + marks, the bars' labels, the current-difference edge
  and the number clicks.
- Both gutters are the same width. When the panes show a difference, `show` sets that width once
  (`_step_gutter`). The width never depends on the rungs in view. It makes room for two things:
  - The largest rung number that the step can show (`PanesContent.last_number`), with the widest mark. The
    window sets it from `ProgramChange.most_rungs`, plus one for the place where a new empty rung can go.
    `most_rungs` counts the larger side of each difference, so it is the most rungs that CLICK can hold at
    any step.
  - The widest bar label, if the step can show bars. A bar never counts more than `MORE_RUNGS` rungs, so
    its label is at most as wide as "↕ 5 more".

  So a press on a bar or the fill never changes the width, and the columns never move. A number and its
  mark have `_MARGIN` pixels on each side. The numbers end at the same place, so their digits line up. If a
  layout ever holds a wider number or bar, `_draw_rows` widens the gutters, so nothing in them is cut.
- Each pane has its output column (AF) at its right, behind a grey line, as CLICK has. It is a third Canvas
  (`_Pane.output`) that scrolls up and down with the rungs but never sideways. A rung's instructions
  (`RungDrawing.outputs`) go there, and the rest of the rung goes on the Canvas between (`_conditions`). Both
  output columns are as wide as the widest output in either pane. Only the condition columns scroll sideways.
  So a mark in the output column is always in view sideways, and `_cell_marks` leaves it out.
- `_fit_boxes` sets how wide an instruction may be: 40% of a pane, but at least 210 px (`_BOX_LEAST`). A wider
  box puts its fields on more lines (`box_max` in `src/clicknick/ladder/AGENTS.md`). `_draw_rows` always
  leaves the condition columns at least 40 px of the pane (`_CONDITIONS_LEAST`). Tk hides a Canvas with no
  width.
- The output column's width counts only a rung's instructions (`_output_width`), not its comment. A comment
  line that would reach past the grey line ends in "…" (`_fit_comment`). The mark behind a changed comment
  ends at the same point. `_draw_rows` gives each pane the room for a comment once it knows the output column's
  width (`_Pane.measure`). `_paint_entry` cuts the comment when it paints the rung.
- Every read of how wide the condition columns are goes through `_Pane.seen_width`. It returns 0 when Tk does
  not show the Canvas, and `marks_in_view` then counts no mark as seen.
- Both panes draw their condition columns from one table of widths (`_measure_columns`). Each column is as wide
  as the widest thing that any rung of the step puts in it, in either pane (`column_widths`). The table counts
  every rung that the step can show on both sides, those behind the bars too (`PanesContent.rungs`). For a
  difference, those are its rungs and the unchanged rungs right above and below it (`step_rungs`). A whole
  program counts all its rungs. `show` measures the table, and a press on a bar (`show_more`) keeps it. The
  columns line up from rung to rung and never move while the user stays on a step.
- Over each pane, a row of column letters stays in place while the rungs scroll up and down (`_Pane.letters`).
  It is built like the body: a blank cell over the gutter (`corner`), a Canvas of letters over the condition
  columns (`column_letters`), a grey line, and a Canvas with "AF" over the output column (`output_letter`).
  The blank cell reaches to the left rail. It ends in a line like the line between two letters. CLICK draws
  the same blank cell over its rung numbers. The letters' Canvas starts `_LETTERS_IN` pixels right of the
  rungs' Canvas. So `_move_sideways` scrolls the letters `_LETTERS_IN` pixels further than the rungs, and each
  letter stays over its column.
  `_draw_rows` draws the letters from the column table (`_letter_widths`). A column that no rung draws gets no
  letter. `_move_sideways` scrolls the letters with the condition columns. Every sum of the view's height counts
  the row (`_letters_height`).
- A bar such as "▲ 5 more" is a `ShownRung` with `more` set. Its `state` is "same" and its `block` is None. Code
  that counts the rungs of a pane must leave these bars out. The bar is a grey band across the whole pane, with
  its label in the gutter. Both sides show the same bars. Tab reaches the left side's bars, and Enter or Space
  presses one. A click on a bar on either side does the same.
- A press on a bar shows up to `MORE_RUNGS` more unchanged rungs, above or below, in both panes. The bars stop at
  the next difference. An end with no rungs left has no bar.
- The window remembers how many more rungs the user asked for (`_extra`). Another difference, step, choice,
  save or comparison starts again from none. When it does, the window calls `RungPanesView.forget_presses`, so the
  view forgets the same presses. A press on a bar draws only the panes (`show_more`). The card stays as it is.
- The panes always fill the view's height, even when their rungs are shorter. Then the bottom of each pane is
  empty. Before a press, `show_more` shrinks the panes to their rungs, so the empty part counts as free room.
  After the press, if the rungs start at the top, the panes fill the view again. That only grows the empty part,
  so nothing moves.
- When the empty part could hold a small rung and the panes show a bar, the view calls the window's `on_room`
  (`_fill_panes`) from a timer. The window adds unchanged rungs at the bars, one at a time, to `_extra`.
  The bar below goes first, and then the bars take turns. It adds a rung only while every row still fits
  (`RungPanesView.rows_height` against `seen`), so the panes never start to scroll. It adds nothing while the
  view leaves rungs out or scrolls (`blank` returns 0).
- Each pane's heading is a grey bar with a radio button (`show_keep`): **Keep as is** on the left,
  **Use change** on the right (`KEEP_AS_IS`, `USE_CHANGE`). Both share `RungPanesView.keep`: True is
  **Use change**. **Use change** takes the difference, the nicknames or the delete. **Keep as is** skips it. A click calls the window's `on_keep` (`_on_take`), which toggles the choice only
  when it differs from `_taken`. With nothing to choose, the radio buttons are hidden. A dark line
  (`_PANE_SPLIT`) divides the two panes.
- A press keeps the rungs that the user sees in full view (`_Pane.anchor`, on the left pane). For a bar below
  them, they stay where they are, and the panes grow into free room. For a bar above them, the panes grow into
  free room and the rungs move down by as much (`grow_above`). The panes grow only as far as the start of a rung,
  so the top of a pane is never the middle of a rung. With no room, the panes scroll down to the next rung
  (`start_at_a_rung`). If too few rungs follow for that, the panes get lower instead. Neither happens when it
  would hide a red rung.
- `move_to` stops when the last row reaches the bottom of the panes. So `scroll_to_anchor` cannot always bring a
  rung to the top.
- The user checks the red rungs before a paste or a delete (`PanesContent.check`). With too little room, the view
  tries these in turn. Both panes stay open at each step.
  1. It leaves out the unchanged rungs next to the change. Then it brings back the nearest of them while they
     fit: first the rung just above the change, then the rung just below it, and so on (`_add_back`, `_stay`).
  2. It also leaves out the bars (`bare`). A taller window brings them back.
  3. It scrolls, with the bars back in place. With less room than one small rung, it hides the headings too.

  The view never makes a drawn rung smaller, and it has no one-line form of a rung.
- A bar's count includes the unchanged rungs that the view left out next to it (`_dropped`). A press shows those
  rungs first. The view asks the window for more rungs only when the bar's count is larger. Where the model has no
  bar, the view adds one for the rungs that it left out.
- A press shows the left-out rungs at the bar's end only, above or below (`_unfolded`). The other end stays as it was.
- After a press, the view leaves out no more rungs than it did, and scrolls instead (`_asked`). It does so until
  the window calls `forget_presses`.
- A yellow strip counts the red rungs that are not fully in view. The strip shows only while a red rung is out of
  view. A rung that is cut in half counts as out of view (`out_of_view`). A press on a bar keeps the red rungs in
  full view, so the press alone does not bring up the strip.
- The user must see the changes on both sides before a paste, so the strip asks them to scroll sideways. It does
  so while a marked cell of a changed rung is out of view to the side, in either pane (`_changes_aside`). Only
  rungs that are in view up and down count. A mark counts as seen once it has been in view at this step
  (`_seen_marks`), so the strip clears once the user has seen every mark. Only `_note_seen` adds to
  `_seen_marks`, and only its timer runs it. So a mark counts only where the panes stop, not at a place they
  pass through while a step opens. A mark's key is its pane, its rung's number in that pane, its rung's
  `compare_key` and its span. Two equal changes in different rungs are two marks to see. If CLICK is read
  again during the step, a mark stays seen only if its rung kept its number and its content.
- When a changed rung is wider than the panes, the view keeps room for the strip, even if every rung fits up and
  down (`_keep_strip_room`). The panes use that room while nothing is out of view. The warning must never cost a
  rung to check. So if the kept room cuts off a red rung, the panes scroll to show the red rungs. If that is not
  enough, they take the room back (`_spare_the_rungs_to_check`).
- In a window of 600 pixels or less, the yellow notice at the top shows its first sentence, and a click, Enter or
  Space opens it. An open notice that has too little room scrolls.
- A layout calls `update_idletasks`, which runs idle callbacks. So `LayoutTimer` starts each layout from a timer,
  and no layout runs inside another.
- The list of files is on the left, and the card and the panes are on the right. A divider between them
  (`_split`) lets the user drag the list wider or narrower. The list runs down the whole height of the window,
  so it takes no height from the card or the panes.
- The list (`FileList` in `review_file_list.py`) shows each file as a card (`FileCard`, built by `_file_card`).
  A card has a status mark, the file name, and a grey line with the rung count and how the file compares with
  CLICK (`_detail`), such as "15 rungs · 4 changed". If the program's CSV starts with a comment, the card shows
  it on a third line. A program only in CLICK shows `_DESC_ONLY_IN_CLICK` there, and the nicknames show
  `_DESC_NICKNAMES`. The cards scroll when they do not fit. A click, the arrow keys, Page Up, Page Down, Home
  and End choose a card. `FileList.select` changes the selection without calling the window back.
- The cards of files that need nothing from the user go under the others, in an **Up to date** group
  (`FileCard.up_to_date`, from `_up_to_date`). A file is in the group when its card says "Up to date", or when
  the Tags row says "Synced". Every other card keeps its place in the order of the rows, above the group. The
  group is closed when the window opens. A closed group shows its heading, "▸ Up to date (N)", and under it the
  names of its files. A click on the heading opens or closes it. The keys go through the cards in the order
  that the list shows them (`FileList.order`), the closed group's cards too.
- The group stays open only if the user opened it with a click on the heading, or with a click or a key that
  moved onto one of its cards (`_user_opened`). While the selected card is in the group, the group also shows
  its cards (`FileList.opened`), so the selected card is never hidden. If the user did not open the group, it
  closes again once the selection leaves it. A click on the heading while the selected card is in the group
  changes only the user's choice, which takes effect once the selection leaves. So when a save makes the current file match CLICK, `show` opens
  the group for a moment, and the window's move to the next row closes it again.
- A card's index in `FileList` is its row's index in `_items`, wherever the list shows the card. So the window
  uses the same index for a row and its card. Each `show` puts every card in the group or out of it again, so
  a file moves when CLICK saves it, when a Sync writes the tags or the nicknames, or when a save shows that it
  differs again.
- `_fit_list` sets the list's width. The list is as wide as its longest name and grey line need
  (`FileList.wanted_width`), up to `_LIST_MOST`, or as wide as the user dragged it (`_list_width`). While the
  right side is narrower than `_RIGHT_ROOMY`, the list gives up width first. The card and the panes always keep
  at least `_RIGHT_LEAST`, and the list keeps at least `_LIST_LEAST`.
- `_fit` shares the height between the card and the panes. The panes first get the height of their strip and
  one small rung (`RungPanesView.least`), and the card gets its heading line and toolbar, and its lines if it
  is open. The card's height counts the heading line and the footer together (`StepCardView.fit`). Then the
  card's notes and the notice give up height. So the strip is always in view when a red rung is not.
- The window opens at `_OPEN_SHARE` (85%) of the screen's work area, in the middle of it (`_open_geometry`).
  It never opens smaller than its smallest size, unless the screen is smaller. `minsize` sets that size
  (`_least_wide` by `_LEAST_HIGH`, about 834 by 480 at 96 DPI, scaled for the screen). A size grip sits in the
  bottom-right corner (`_grip`). The padding at the right and bottom edges is at least as wide as the grip
  (`_pad_end`), so the grip covers none of the list or the panes.
- After a plain folder's files change, the After pane shows no source from them, because Load rungs uses the
  rungs that the window read (`_proposed_sources`).
- `tests/test_review_layout.py` measures all of this with real widgets that the user does not see.

## Steps

- A paste in CLICK replaces the selected rungs, also if the paste has more or fewer rungs than are
  selected. Each difference is one step (`ProgramChange.steps`). A step does
  one of three things. It pastes over all the CLICK rungs that the difference replaces, it pastes over a new
  empty rung, or it deletes rungs. No delete follows a paste. The steps run from the top, so each step's rung
  numbers are the ones that CLICK shows.
- Sam tried these by hand in CLICK:
  - "You can Shift + Down to select multiple rungs, and then paste over them."
  - A paste of more or fewer rungs than are selected replaces all the selected rungs. He pasted 2 over 3, 3 over 2
    and 2 over 1.
  - A paste over several rungs erases the comment of each one.
  - A paste over every rung of a program leaves only the pasted rungs.
  - A selected End, or a subroutine's selected Return, is gone if the paste has none.
- The button that puts a step's new rungs on the clipboard reads "Load rung" when the step pastes one rung,
  and "Load rungs" otherwise, on the card and the strip alike (`load_label`). In the text that a user reads, "copy" means only Ctrl+C in CLICK. The code keeps its old names
  (`_copy_rungs`, `_copied`).
- When a step that pastes opens, ClickNick loads its new rungs (`_load_on_open`). The load waits for idle, so
  the card shows first. It says nothing if it fails or if no CLICK is connected. The card's Load rungs is then
  the main button, and a click on it says why. A step whose load asks about a comment that ClickNick could not
  read loads nothing until the user clicks Load rungs (`_loads_on_open`). A question box must not open while
  the user works in CLICK.
- `_copy_seq` is the clipboard's count after the step's load. While the count is the same, the clipboard holds
  the step's rungs (`_holds_step_copy`), and Next is the main button. Once it changes, Load rungs is. The count
  is the window's own, so a load in another Review Changes window does not count as this step's. While the step
  is loaded, `_watch_step` reads the count every 200 ms (`_STEP_WATCH_MS`).
- If the user repeats a paste or a delete of several rungs, CLICK can lose good rungs. So the window does not
  forget that a step may be pasted (`_maybe_pasted`). A step counts once the user clicks Load rungs, once a
  Ctrl+C check loads the rungs, or once the user agrees to a delete. Rungs that ClickNick loaded as the step
  opened count only once CLICK has been the foreground window while they were on the clipboard
  (`_seen_in_click`, `_load_unused`). Before that, the user cannot have pasted them. `_click_in_front`
  compares the process of the foreground window with CLICK's, and sends CLICK no message. A load that was not
  used is dropped when the user leaves the step, so the next visit loads again. While a step may be pasted:
  - If the user leaves the step without **Next**, ask whether its work is in CLICK (`_settle_copy`).
  - If a choice or a new comparison leaves the step the same, it stays loaded, with the same clipboard count.
  - If the step changes, copy the program whole until CLICK saves (`_note_unplaced`). That happens when the
    folder is read again, when CLICK saves before the paste, when the workspace build fails, or when nothing is
    connected for a moment. If CLICK's save clearly holds a paste (`_save_holds`), go on with what is left.
  - If `rung apply` asks for other rungs and the copied step is still there, stay on the step and say why
    (`_say_why_kept`).
  - Closing the window does not ask. The window then forgets the copy.
- A plain delete step loads nothing, so it counts only after the user agrees to a delete. Nothing warns
  the user before a second delete except the check against the red rungs.
- A click on a rung's number selects the rung, and CLICK shades it. If the user only clicks into the rung's
  logic, CLICK inserts the paste above that rung and keeps the rung. Insert Rung After Cursor leaves the cursor
  on the new empty rung without selecting it, so a paste there also goes above the empty rung. CLICK 4.00 was
  observed to do both. The status bar shows the same cursor position whether the rung is selected or not. Each
  step that pastes over a rung says to click the rung's number (`_select_line`).
- The Insert key opens a box in CLICK with What? (Rung, Row or Column, at first Rung), Where? (Before Cursor or
  After Cursor, at first Before Cursor), How Many? (at first 1) and OK. Sam said on 2026-12-03 that it is the same
  in all CLICK versions, with a screenshot of the box in CLICK 3.71. The step that adds rungs names the rung to
  click and these choices. For rungs after the last rung, it names that rung and After Cursor (`PasteStep.last`).
  A program with no rungs needs no Insert, because a click on rung 1's number is enough.
- Delete in CLICK also acts on the selection. With a rung selected, it deletes the rung. With only the cursor in
  the rung's logic, it deletes the instruction under the cursor, and the rung stays. From a selected rung, each
  Shift+Down adds the next rung. From the cursor in the logic, the first Shift+Down selects only the cursor's
  rung, so a selection started there ends one rung short. After a delete of every rung, nothing is selected and
  the cursor is at 1:1:A. A paste there adds exactly the pasted rungs. A paste into a new subroutine does the
  same. In a program with no rungs, a click lower down the number column can select empty rung 2 or 3. A paste
  there keeps the empty rungs above it. CLICK 4.00 was observed to do all of this, with keys and clicks that the
  runner sent.
- A step that replaces rungs or deletes rungs says not to paste or delete if the selection does not match the red
  rungs in the first pane. The first pane draws the nicknames in CLICK's database (`_nicknames`). It reads them
  from the store's `base_state`, which a Sync updates before CLICK saves. CLICK's ladder grid shows the same
  names, because a nickname belongs to the address. With no store, the pane reads the `nicknames.csv` of CLICK's
  last save (`click_nicknames`). The second pane draws the nicknames that the user has after the paste
  (`_after_nicknames`). For the workspace, those are the store's `visible_state`, with the Tags that are not
  synced yet. For a folder, they are the folder's `nicknames.csv` laid over the first pane's, unless the user
  skipped the nicknames. A rung without pyrung source shows its pane's nicknames in its tooltip too. pyrung's
  source in the tooltips keeps the names of the build's `nicknames.csv` until CLICK saves. ClickNick does not
  rewrite that file on a Sync, because it belongs with `src/plc`.
- The window observes the store that the panes take their nicknames from (`_nicknames_store`). Each change to
  the store, such as a Sync, an edit or a discard, clears the nicknames that the window read. Then
  `_names_timer` draws the panes once with `keep_scroll`, and only if they differ (`_redraw_nicknames`). So the
  scroll, the pressed bars and the step stay. The watch tick picks up a store that replaced the one before. The
  window stops observing the old store then, and when it closes.
- A selected End or Return goes away if the paste does not bring it back (`lost_ends`). ClickNick counts those with
  a condition and those without one separately. `_end_notes` warns before a step and before a whole copy if the
  paste has fewer of one kind. pyrung's export always ends a program with one, so this takes a folder of edited
  CSVs, a conditional Return that was removed, or a skipped difference.
- A step's card has its own texts, in this file: `_select_line`, `_check_line` and `_act_line`. They say to
  click the first rung's number and press Shift+Down until the last rung is selected too. For one rung, they say
  to click its number. A delete of every rung does not name CLICK's last rung. ClickNick counts only CLICK's last
  save, and CLICK can hold pastes that ClickNick has no record of. A paste into a program with no rungs says to
  click rung 1's number first (`_whole_placement`). The questions in message boxes still use `delete_rungs` and
  `select_rungs` from `ladder/program.py`, which have no boxes.
- On the card, `key("Ctrl+V")` marks a key and `rung(19)` marks a rung number. `StepCardView` draws each one as a
  small box, in a `tk.Text` for each line. `StepCard.text` and `plain` turn the boxes into square brackets. A
  message box cannot draw the boxes, so its text never uses `key` or `rung`.
- Some texts outside a Review Changes step tell the user to paste a rung again over CLICK's copy of it, because
  ClickNick cannot read that copy. Each one names the steps in order: click the rung's number, then paste
  (`paste_again`). A user who acts as they read would otherwise paste before the click. Most of these texts
  also end with the save. A text that sends the user to their own copy of the program leaves the save out. A
  text about several rungs names the rungs again in its step, such as "each rung that ClickNick cannot read"
  or "each rung in the list". The step can be sentences away from the list. `paste_again` takes these words as
  `which`. These texts are this window's refusals, `prepare_rungs_load`'s refusals, the analysis notices in
  `services/`, the Simulator's refusal to run, the Paste Again box and `clicknick-rung program save`. Each
  such text about a whole program says to delete all its rungs first, and then paste (`clear_before_paste`).
  `paste_again`, `clear_before_paste` and `delete_rungs` live in `ladder/program.py`, which `services/`, the
  views and the CLIs can all import.
- These texts say neither:
  - This window's notes on an old encoding or a rung that ClickNick cannot read (`_legacy_note`,
    `_legacy_line`). The step under each note says how to select the rung, or how to delete the program's rungs.
  - The text about rungs in an old encoding in the Paste Again box and in `clicknick-rung program save`. The
    box offers Review Changes, whose steps say how. A finding can also have no rung number. Review Changes then
    pastes the program whole, and a text about the rung's number would be wrong.
  - The comment of the empty rung that `program_save` writes in place of a rung that it cannot read, such as
    one inside a For loop (`_stand_in`, "Paste it again."). The user sees it in `src/plc/` and in the diff.
    Every message about that rung already says how.
- The runner also saw Ctrl+Shift+End, pressed from rung 1's number, select every rung. The texts name Shift+Down,
  which the earlier texts named, until a person has tried Ctrl+Shift+End. Record the result on the
  issue if changing these instructions depends on that check.
- The Copy switch's **Whole program** clears the program in CLICK and pastes it in one piece.
- You can take or skip each difference. A difference is one non-equal opcode (`DifferenceKey`). If you skip
  it, CLICK keeps its rungs there. Steps are numbered from what CLICK holds given the skips
  (`steps(skipped, pasted)`). **Whole program** copies `merged(skipped)`. There are two exceptions. One is a
  program whose skipped difference keeps CLICK's legacy-encoded rungs. The other is a program with a comment
  that ClickNick could not read (see "Comments that ClickNick could not read"). The window steps through both.
- A difference locks once its step is done ("Next"), not when it is copied.
- Choices last only as long as the window. `carry_skipped` moves them onto the comparison after a CLICK save.
- Under "Changed rungs", the window still copies a program whole when its steps number `_MANY_STEPS` (6) or
  more. These are the exceptions (`_copied_whole_for_steps`):
  - Its paste as chosen (`merged`) has `_SLOW_PASTE_RUNGS` (100) rungs or more.
  - CLICK holds legacy-encoded rungs of it. A whole paste would paste the skipped rungs again from ClickNick's
    reading of them.
  - A step of it is done.
  - Its rungs were asked for by number.
  - The user clicked **Step Through** for it.
  - It has a comment that ClickNick could not read (`_has_unread_comments`).
- A whole copy of a program with no rungs copies nothing. The step is deleting its rungs in CLICK.
- A program whose CLICK copy ClickNick cannot read is copied whole (`ProgramChange.unreadable`). Two checks
  can refuse that copy. Review Changes runs both before it shows the prompt, and again at the copy.
  `_placeholder_refusal` refuses an empty rung or an UNDECODED marker in the folder. `_dropped_refusal`
  refuses a folder that leaves out a CLICK rung that ClickNick cannot read (`dropped_unreadable`), because the
  whole paste would delete that rung in CLICK. A difference with fewer folder rungs than CLICK rungs drops
  each unreadable rung in it.
- `dropped_unreadable` cannot tell the rung's logic from another rung. It misses a dropped rung when the same
  difference adds a rung in its place. It refuses wrongly when the user writes the rung's logic in its place
  and deletes a rung next to it in the same difference. A finding with no rung number makes every rung
  unequal, so the program is one difference, and a rung added anywhere hides a deleted call.

## The Ctrl+C check

- The check is optional. The user can select rungs in CLICK and press Ctrl+C. ClickNick then compares CLICK's
  copy with the step's red rungs. In a step that adds rungs, it compares the copy with one empty rung. The code is in
  `services/copy_check.py`. Rungs compare by `compare_key`, as in the rest of the window, and follow the
  **Ignore comment spacing** option. If laddercodec cannot read a copied rung's comment, only the logic counts.
- `CopyWatch` in `review_copy_check.py` notices the copy. It runs only while `_check_step` returns a step. Every
  200 ms it reads a count that Windows raises at each clipboard change (`clipboard_sequence`). When the count
  changes, it asks whether the clipboard holds CLICK's rungs (`holds_click_rungs`). Neither call opens the
  clipboard, so ClickNick never reads a copy of anything else. ClickNick does not use a clipboard listener,
  because the listener would run Python inside Tk's message loop.
- The check skips a copy that ClickNick made. `copy_to_clipboard` notes the clipboard's count after each write,
  and `holds_own_copy` compares it with the count now. That covers Review Changes and Load Ladder CSV. It does
  not cover `clicknick-rung load`, which runs in another process.
- The check does nothing while a message box is open. Tk runs its timers inside the box, and the step can
  change when the box closes. So every box opens through `_ask`, which counts the open boxes. If the user
  copied CLICK's rungs while a box was open, the card then asks for Ctrl+C again (`_say_copy_dropped`).
- The card says "Selection matches" only if the copy can come from no other rungs that CLICK holds.
  `_in_click` is the one list of every program that CLICK may hold at this step. It gives each program's
  rungs as CLICK holds them, or None when ClickNick does not know them. ClickNick does not know them for:
  - a program whose CSV in the folder could not be read (`_left_out`);
  - a program with pastes that ClickNick cannot place (`_unplaced`);
  - a program with rungs in CLICK that ClickNick cannot read (`unreadable`).

  A program only in CLICK counts with its rungs in CLICK. The check searches every program in the list.
  `Outcome.MATCH` and `Outcome.PASTED` need the copy to be found in one place only, and no program to be None.
  A step that adds rungs matches only if CLICK holds no other empty rung. Any new place where CLICK can hold
  rungs must go into `_in_click`.
- Until the check finds something, the card's notes say what to select and copy for the step's kind, and
  what the check then does (`_WAIT_HINTS` in `review_step_card.py`).
- On a match, a step that pastes loads its new rungs again through `_copy_rungs`, as Load rungs does,
  because the user's Ctrl+C replaced them. That sets `_copied`. So the window asks before the user leaves the
  step, and before Restart. One case does not load: a step whose Load rungs asks about a comment that
  ClickNick could not read. A question box must not open while the user works in CLICK, so the card tells the
  user to click Load rungs. On a match, a delete step only says to press Delete.
- Every other result leaves CLICK's copy on the clipboard:
  - The copy may come from another place too (`SAME_ELSEWHERE`). The card says that the content matches. It
    names the other places, and each program whose rungs ClickNick does not know. Then it asks the user to
    check the rung numbers and click Load rungs.
  - The copy is the step's new rungs, and CLICK holds them nowhere (`PASTED`). The paste may already be in
    CLICK, so the card says not to paste again, and Next turns on. A rung that CLICK holds somewhere, such as
    a moved rung, is never `PASTED`. Nor is a copy while a program's rungs are unknown.
  - ClickNick cannot read a copied rung (`decode_copied` returns None). The card says to compare by eye.
  - Anything else does not match. The card says what was copied.
- If the step was loaded and then the user's copy replaced it, the Load rungs line says so (`_replaced_at`).
  Only that step's card says it.
- A program that ClickNick copies whole has no check. It replaces every rung, so there is no selection to check.
- Tests never use the real clipboard. For every test, `tests/conftest.py` replaces `_user32` in
  `ladder/clipboard.py` and `win32clipboard.OpenClipboard`. A call that reaches them fails the test through
  `pytest.fail`, which `except Exception` cannot catch. A test fakes `read_from_clipboard` and `decode_copied`.

## The strip on CLICK's ladder grid

- Every step of a difference shows a strip of one line on the connected CLICK window's ladder grid, so the
  user can do the whole step from CLICK. A whole program and the tags row have no strip. It sits in the row of
  column letters, from the rung-number column to the AF column. `ClickStrip` in `views/click_strip.py` draws
  it. The window's attribute is `_click_strip`, so that it is not confused with the panes' yellow strip.
- `_toolbar_card` sets `StepCard.click` (`_click_step`). `_update_card` gives the strip the card that the
  heading line draws, so the two always say the same thing. `strip_texts` in `services/review_strip.py`
  returns the texts that the strip can show, from the longest to the shortest. The strip shows the first one
  that fits left of its buttons. If none does, it shows only the buttons, and if they do not fit, it hides.
- The strip names the step and the program, then says what to do with each rung once, such as
  `2/3 · Main Program · Select [4]–[6] · [Ctrl+V]`. "Select" stands for the card's click on the rung's number
  and Shift+Down. A step that adds rungs names the Insert first, such as `Insert after [9] · Select [10]`. A
  program with no rungs needs none. The texts mark each rung number and key (`rung`, `key`), and the strip
  draws them as boxes. A key is flat, in a grey outline and not bold, so that it does not look like
  one of the strip's buttons. The shorter texts drop the program's name, then the words, and
  always keep the rungs and the key. A message of ClickNick's never takes the step's place. A result of the
  Ctrl+C check shows as a mark and a short phrase in place of what to do. A step that pastes
  names Ctrl+V only while the clipboard holds its rungs. Until then, it names what to select, and Load rungs
  is the main button. That includes a load that asks about a comment first. A delete that asks first says
  to click Delete… in ClickNick (`ClickStep.first_in_clicknick`).
- The buttons are **Next ▸** on every step while the card's Next is enabled, and **Load rungs** before it on a
  step that pastes (`strip_buttons`). Load rungs is white while the clipboard holds the step's rungs, and blue,
  the main button, once it does not. Next is then white. A press does what the card's button does now
  (`_on_strip_press`), and does nothing while a message box is open. Its question boxes open through `_ask`.
- The buttons are a second window (`_button_top`) without `WS_EX_TRANSPARENT`, so they take the mouse. It
  has `WS_EX_NOACTIVATE`, `WS_EX_TOOLWINDOW` and `WS_EX_TOPMOST`, so a click leaves CLICK the active window.
  The buttons are labels, which react on the button's release (`ClickStrip.press`). No one has checked in
  CLICK that the grid keeps its keyboard focus after a click on them.
- `detection/ladder_grid.py` finds the grids and sends CLICK no message. Each open program has a window
  in CLICK's MDIClient, and the window's title is CLICK's name for the program. The user can tile or
  cascade them, so several grids can show at once. In CLICK 2.60, 3.71 and 4.00, the MDIClient's first
  child was observed to be the active program window. CLICK 2.60 was observed to give the grid the class
  `AfxFrameOrView42u`, and CLICK 3.71 and 4.00 `AfxFrameOrView100u`. So the lookup matches the start of the
  class name. A program window minimised inside CLICK has no grid.
- The strip goes on the grid of the program window whose title is the step's program (`step_window`),
  active or not. `ClickStep.program` is CLICK's name where Review Changes knows it, from a legacy record.
  Otherwise it is the stem of the program's CSV. `program_save` drops from the stem what Windows refuses
  in a file name (`program_stem`), so `shows_program` also compares the stem of each title.
- If no program window shows the step's program, the strip goes on the active grid and asks the user to
  open the program first. It does the same when another of CLICK's windows lies over the program's grid.
  A maximised program window does this to the windows behind it. `cover` then returns "click". Opening
  the program from CLICK's Navigation tree should bring its window to the front in both cases. No one has
  checked that. The main window's title also names the active program, but the strip reads only the
  program windows' titles.
- The user can zoom CLICK's ladder with Ctrl and the mouse wheel, from 50% to 150%. CLICK 3.71 and 4.00
  were observed to grow or shrink the rung-number column, the letter row and the AF column with the zoom.
  CLICK 2.60 did not zoom with Ctrl and the wheel. So `GridMeasure` in `services/review_strip.py` finds
  these parts in the grid's pixels. `capture_screen` in `detection/ladder_grid.py` reads the pixels from
  the screen and sends CLICK no message.
- `GridMeasure` reads the top of the grid in one capture. The first dark pixel down the corner cell is the
  line under the letter row. The height of the letter row tells the zoom. In a band of rows below it, a
  column of pixels that is dark in most rows is a line that runs down the grid. The rung-number column
  ends at the line nearest to where the zoom puts the left rail. A selected rung was observed to draw a
  line just right of the rail. So the edge of the corner cell in the letter row counts where it shows. The AF
  column starts at the rightmost double line that leaves it at least about as wide as an empty AF column.
  CLICK 4.00 was observed to widen the AF column to fit the text of the coils. The cursor box, a
  selection and the rungs draw lines too, but elsewhere.
- `tests/fixtures/ladder_grid/` holds captures of CLICK 4.00's grid at 50%, 100% and 150% zoom: empty,
  with a branch whose line runs down the band, and with the rung selected. `tests/test_review_strip.py`
  checks that `GridMeasure` finds the parts in each.
- A capture waits for the screen to be drawn. That took about 17 ms on a 60 Hz display, whatever the size
  of the capture. So `GridMeasure` reads the pixels at one tick in five, and at once when the grid's width
  changes. A read can catch CLICK halfway through drawing the grid. So a measure counts only once two
  reads in a row agree on it. Until then, `GridMeasure` returns the measure that it kept, and it reads
  again at the next tick. If the reads keep disagreeing, it goes back to one tick in five.
- `GridMeasure` reads only what CLICK's own pixels show, and `cover` says where they show. If another
  window lies over the corner cell, it reads nothing and returns what it returned last. If another
  window lies over the rail or the AF column's double line, the measure that it kept counts for that
  part, grown by the zoom. A Review Changes window over the right edge of the grid leaves the rest to
  read.
- If the pixels show no letter row, the parts that `GridMeasure` returned last count. Before any read,
  those are `NUMBER_COLUMN`, `LETTER_ROW` and `AF_COLUMN`, grown by the display's DPI over 96. These sizes were measured at 100% zoom on CLICK 2.60, 3.71 and 4.00. If the
  pixels show the letter row but not a line, and `GridMeasure` has kept no measure, the same sizes count
  for that part, grown by the zoom that the letter row shows. CLICK runs without DPI awareness, so
  Windows stretches it on a scaled display. No one has checked the strip on a display scaled above 100%,
  or on a second monitor.
- At 50% zoom, the letter row is 9 pixels high, too low for the smallest font. The strip is then taller
  than the letter row and lies over the top of the first rung that shows.
- Every 100 ms while the card has a step for CLICK, the strip follows the grid. It hides when no CLICK is
  connected, when CLICK is minimised, when the active program window shows no single grid, and when a
  window of another program covers part of its place (`cover` returns "other"). The strip is a topmost
  window. Without that check, it would show over the other window.
- On CLICK 4.00, Tk was observed to ignore the `WS_EX_TOPMOST` style and a `SetWindowPos` to
  `HWND_TOPMOST` until `-topmost` was set. The strip lay under a CLICK window that was topmost. So
  `_build` sets `-topmost`. With it set, a probe with a second topmost Tk window showed that each show
  puts the strip above a topmost window that showed after it. So the strip makes no other call to stay
  on top.
- The strip never activates, and the mouse passes through it to CLICK (`WS_EX_NOACTIVATE`,
  `WS_EX_LAYERED` and `WS_EX_TRANSPARENT`). `WindowFromPoint` skips it for the same reason, so `cover`
  never finds the strip itself. `WindowFromPoint` does find the window of the buttons, so the strip passes
  it to `cover` (`skip`), and a point under it counts as a point where the grid shows.
- While a message box is open (`_ask`), the strip hides, because the Ctrl+C check and the buttons do nothing
  then. It shows again at its next tick. The caller can change the step before then.
- Only one strip shows at a time, though each Review Changes window has its own. A window that gets the
  focus claims the strip (`ClickStrip.claim`). The strip of the window claimed last that has a step for
  CLICK shows. Two strips in one place would draw over each other, and `cover` cannot see either of them.

## Comments that ClickNick could not read

- `program_save` leaves out each rung comment that laddercodec cannot read, and records it in
  `unread_comments.json` (see `ladder/AGENTS.md`). The rung's logic stays, so the rung compares equal to a
  proposed rung with the same logic. The diff then never shows that a paste erases the comment.
- `compare_bundle` reads the record from CLICK's folder. It also reads the record from the proposal's
  folder, if that folder holds one. A copy of another CLICK window holds one. `ProgramChange` lists the
  rungs in `unread_comments_before` (CLICK's) and `unread_comments_after` (the proposal's).
- `compare_bundle` also lists CLICK's record for a program that is only in CLICK, and for each program
  of a folder without `main.csv` (`BundleComparison.unread_comments`). Nothing is compared for that folder,
  but each of its programs is copied whole.
- A paste or a delete in Review Changes loses such a comment in these cases:
  - A step pastes over or deletes CLICK's rung (`unread_comments_in`). Every rung that the paste replaces
    counts. A pure delete counts, because the rung may have moved.
  - A step pastes the proposed rung.
  - A whole copy writes the program. A record with no rung number counts only here and in the next two.
  - The user deletes CLICK's rungs, because the program is copied whole and has no rungs (`_empty_whole`).
  - The user deletes a program that is only in CLICK. The program may have been renamed.
- Under **Whole program**, and for a program of `_MANY_STEPS` steps or more, the window steps through a
  program that has such a record (`_has_unread_comments`). The steps leave the equal rungs alone.
- Every other paste or delete that loses such a comment asks first (`_agrees_to_lose_comments`), with
  Cancel as the default. The question names each rung. For CLICK's rung, it says that CLICK loses the
  comment. For a proposed rung, it says that the rung arrives without the comment from the proposal's
  source. Each question also says how to keep what CLICK has.
- A delete loads nothing, so there is no Load rungs to ask at (`_deleted_unread`). The button reads "Delete
  rung N…", "Delete all rungs…" or "Delete program…" until the user clicks OK (`_asks_before_delete`). The
  question says that the user deletes the rungs in CLICK and then clicks "Next". It also says that a moved or
  renamed copy has no comment. After OK, the button reads "Next".
- The guard does not cover a paste made outside Review Changes, such as with `clicknick-rung`.

## What was pasted

- What was pasted (`_pasted`) is in CLICK until CLICK saves. A whole copy counts every difference
  as taken. `SavedProgram.save_count` tells ClickNick when CLICK saves (`_note_saves`).
- A Sync rebuild, a Reload or a failed build keeps what was pasted, and so does the Copy switch.
- Suppose the folder is read again before a save. If CLICK would hold the same rungs, the window places the
  paste in the new comparison (`_carry_pasted`). Otherwise it copies that program whole until CLICK saves
  (`_unplaced`), whatever the comparison or the skips say. It treats a program copied whole without a
  comparison the same way.
- **Restart** asks before it forgets what was pasted.
- On the first comparison after a save, a program or deletion marked done may still show as to do in CLICK's
  save. It becomes a step again, unless ClickNick cannot read all of CLICK's copy of it.

## Other rows

- A folder CSV that ClickNick cannot read is left out (`_left_out`), with a notice. It gets no step, and it does
  not hold the window open.
- A program that is only in CLICK (`only_in_click`) is a row like the others. If it is taken, its step is
  deleting it in CLICK. "Next" marks it done, and a CLICK save that still has it makes it a step again. If you
  choose **Keep** on the left pane, the window keeps the program (`_kept`). A kept program does not hold the window
  open.
- The step says to make sure that CLICK's main program no longer calls the subroutine, and then to right-click
  the subroutine in CLICK's list of programs and click Delete (`delete_subroutine` in `ladder/program.py`).
  `clicknick-cli rung apply` gives the same steps. No one has checked what CLICK does when its main program
  still calls the subroutine.
- Main is the last of the folder's rows. The rows of programs only in CLICK come after it. So "Next" reaches
  each delete after main's steps. The user can still click the row sooner. While main still has steps to do, the
  step's prompt says to do main's steps first (`_main_first`). If the delete loses a comment that ClickNick
  could not read, the "Delete program…" button stays disabled until then (`_delete_waits_for_main`). A click on
  main's row forgets the user's OK, so an OK given sooner would be asked for again. A CLICK save can change
  whether main has steps to do. So after a save, the window works out the current row's button and step again
  (`_on_saved_program_changed`), unless the user has copied or clicked OK in that row. It keeps any other message in the
  status line, such as an error from Load rungs. When main differs, `rung apply` says to paste main's changes first.
  A change to CLICK's main program by hand would move the rungs that main's steps name.
- If the folder's main still calls a subroutine that the folder lacks, Review Changes refuses nothing. It pastes
  main with the call and offers to delete the subroutine. For a folder that is not the workspace's, pyrung
  refuses to convert the folder's CSVs to source. The diff shows each of the folder's rungs by its instructions
  instead. For the workspace, the diff reads the workspace's own source.
- CLICK's main program is never only in CLICK, because a folder without `main.csv` is not compared. To empty
  CLICK's main program, the user puts in the folder a `main.csv` that holds only the header row.
- **Stage nicknames** stages the fields that the file sets as one edit in the store
  (`services/nickname_staging.py`). It stages only the addresses that the file lists. Then it opens the Address
  Editor on Changed with **Sync and Close**. The row compares the file with the store's visible rows to find
  what is left to stage, and with the base rows to find what is not synced. The row is done once CLICK's
  database has the fields. You can skip it.

## The Tags row

- Given the workspace source, the first row is **Tags** (`_TAGS_NAME`). It counts the store's rows that are
  not synced (`_tags_unsynced`, from `get_dirty_keys`). It is done when that count is 0, or None without a
  store. A Sync in the Address Editor, an edit or a discard reaches it through the window's watch
  (`_follow_saved_program`).
- `rung apply` stages `src/plc/tags.py` before the window opens (`stage_tags_for_rung_apply`), so the window
  starts on the row. It also opens the window when only tags wait to be synced.
- If it cannot stage the tags, the rungs still go on. That is when the workspace has no `nicknames.pyrung.csv`
  that the stamp in `src/plc` names (`export_matches_stamp`), or when tags.py does not run. Its reply then
  holds a note that starts with `TAGS_NOT_STAGED`, and Review Changes shows that note in a warning
  (`WorkspaceController.review_changes`).
- In place of the panes, the row shows the Address Editor's `AddressPanel` on Changed (`_show_tags_sheet`).
  The window builds it once per store and redraws it from the store's notifications, as the Address Editor
  does. `AddressPanel.show_rows` filters it again each time it shows.
- **Sync** calls the app's `sync_edits`, the same `save_all_changes` as the Address Editor's Sync. First it
  commits a cell still being edited, in the embedded sheet and in every Address Editor. It refuses while a
  row has errors. **Next** (`_skip_tags`) goes on to the next row with work without a Sync. If no other row
  has work, it goes to the last card, which says that the tags are not synced. The row is never marked done,
  so it comes back until the edits are synced.
- A Sync does not close the window. CLICK must save the synced tags first, so `_tags_synced` stays True
  until the next CLICK save. The window closes on a CLICK save only when the tags are synced too
  (`_settled`). The rebuild notice and the counts of programs leave the Tags row out (`_rungs_settled`).
- If the data is replaced or closed, `_refresh_tags` drops the sheet, so that it never edits the old store.

## When the window closes

- The window closes itself when a CLICK save holds everything that it was pasting.
- If a save leaves work to do, the window stays open with a notice. For the workspace's source, the notice says
  that the edited source is then in `backup/src/plc`.
- **Reload from CLICK** closes the windows that show the workspace's edits, because it throws those edits away.
  A window on another folder stays open.
