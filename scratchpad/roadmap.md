# ClickNick roadmap

The one live statement of what ClickNick does next. Cross-repo items and the shared rules are in the plan,
`ssweber.github.io/plan/README.md`. Its numbered "Cross-repo work" items are cited below as plan 1 to 7.

How to use it:

- When an item lands, delete it. This file lists what is still to do.
- Each item says what it needs: **CLICK** (the CLICK software), **PLC** (a real PLC), **Sam** (his judgment
  or an action only he can take), **waits on X** (another repo's release), or **nothing** (refactor only).
  Never queue work that needs nothing behind work that needs Sam.
- Branches go into an always-releasable `main`. There is no `dev`. A session pushes its branch, opens the PR
  and squash-merges it once CI is green and a fresh reviewer has passed the last commit. Only Sam tags and
  releases.
- Test a branch that needs an unreleased pyrung, laddercodec or pyclickplc in its own worktree venv, with the
  sibling's `main` installed there. It merges after that sibling's release.
- Never touch Sam's own CLICK windows, temp folders or SC_.mdb. The runner (item 4) works only on a CLICK that
  it started itself.

## Order

Sam set this order on 2026-12-07. The plan numbers its steps 1 to 5, and this list keeps those numbers. Steps 1
to 3 are done. #242 pinned laddercodec 0.10.0, #243 pinned pyrung 0.23.0, and Sam released ClickNick 0.29.0.
#259 pinned pyrung 0.24.1, whose generated code declares structures as classes. #272 pinned pyrung 0.26.0 and
laddercodec 0.12.0. With them came the tag baseline (`nicknames.pyrung.csv`) and the `as_drawn`
marker.

4. The small follow-ups (nothing), and the user checks that a mock can automate (4b, nothing). 4b ends in one
   page of notices for Sam to read.
5. Links and recording, ClickNick side (item 10, and "Links" below). This step waits on pyrung's console
   commands for every change and its recording core.

## Links (waits on pyrung, and on Sam's approval of the design)

Sam ruled on 2026-11-20 that the pyrung APIs for links wait for a later release: "we can figure out better apis
for this in next release". On 2026-12-07 he put pyrung's links in one step with its console commands for every
change. ClickNick builds its side of links after that pyrung release.

The pyrung session and this session wrote their research on 2026-12-09 in the plan's `links-design.md`. It ends
with two questions for Sam. Should pyrung apply the reached addresses of a patch and report the others? Should a
force on an address that no rung reaches wait, where today it acts at once? Sam approves the design before
anyone builds links.

- pyrung APIs for links (waits on pyrung). pyrung would hold a link on an address that no rung names, and say
  which addresses it can link or resolve. ClickNick then drops its own waiting state: `_held`,
  `_restore_bench` and the patch retry in `simulation_session.py`. The same APIs bring three changes to the
  Simulator: a link on a slot that a range reaches, a dimmed point where no rung touches the address, and a
  placeholder CPU with live switches when no CPU is configured.

## 1. Housekeeping (nothing)

- bob's `run.py worktree rm` deletes each job folder under `../clicknick-wt/buildbot/jobs/` in which nothing
  has changed for 14 days (`jobs_keep_days`). A folder that holds a file named `KEEP` stays. When this file or
  the plan cites a folder, put a `KEEP` in that folder. Every folder cited on 2026-11-29 has one, and so does
  every runner folder with a RESULTS file.
- Eight folders may hold deferred findings that are not in this file yet: `lo-backuprace`, `lo-dataview`,
  `lo-outline`, `lo-simdata`, `sim-offer-once`, `sim2-reload`, `sim3-plan` and `py-cdv-csv`. Read each
  folder's REVIEW and HANDOFF, and move what is still open on `main` into this file. Then delete the folder's
  `KEEP`.
- Two job files hold CLICK answers and Sam's notes that no test, doc or roadmap line holds:
  `sweep/ARC.md` ("CLICK answers", 2026-11-12) and `sweep/USER-CHECKS.md` (Questions 1 to 9, such as how CLICK
  writes the Scr*.tmp files during a save). `io-unassigned/BRIEF.md` holds Sam's ground truth for unassigned
  I/O. Commit these answers to the repo, then delete the `KEEP` in `sweep` and `io-unassigned`.

## 4. CLICK runner (CLICK)

Plan 4. `devtools/click_runner.py` drives CLICK v4.00 unattended, so work that needs CLICK no longer needs Sam.
Its docstring has the modes, the rules and the result format. It runs on the CLICK installed on Sam's desktop
while he is away, and only on a CLICK that it started itself (Sam, 2026-11-15). Sam approved every runner run
on 2026-11-18, until he writes "StopRuns". The runner never writes to the PLC. On 2026-11-25, Sam also
approved the PLC cases that other sessions ask for, until the same "StopRuns". Such a case writes to the
conformance PLC only with `plc_write.py` under round b1's rules, or with round b12's `write_dialog.py`, and
uses one CLICK at a time. Both rounds are in `../clicknick-wt/buildbot/jobs/plc-questions/`. Any other
write to the PLC, and any change to those rules, still needs Sam's go. The PLC login is `admin` (prefilled) /
`123click`, which is deliberately not secret.

Sandbox fallback, only if the desktop stops working: Sam would have to enable Windows Sandbox and run the CLICK
installer in it once by hand. The probe files written for it on 2026-11-13 are gone, so they would have to be
written again.

### 4b. User checks a mock can automate (nothing; Sam judges the wording)

`devtools/record_simulator_gif.py` drives the real Simulator, Console, SimulationSession and pyrung with no
CLICK. In the same way, a "CLICK save" can be a regenerated mock project. About 30 of the open checks below
can be automated like this, as opt-in scripts or tests:

- the Simulator section, except "With pyrung 0.15.2 installed"
- unassigned I/O
- the planned-reload items
- the Data View small fixes, against the simulator's Modbus

A script cannot judge the wording. Collect each notice into one page for Sam to read in one sitting.
The checks are tests in `tests/user_checks` (`make user-checks`). `tests/AGENTS.md` says how to add one, and
where the page of notices goes. The Tag Browser double-click and the CSV Save count are automated there.
Step 1 of 4b built that harness (#214). Step 2 adds the rest in three branches: the Simulator section, the
unassigned I/O and planned-reload checks with the Simulator leftovers, and the Data View small fixes. Step 3
runs every check and hands Sam the page of notices.
These checks cannot be automated without CLICK: the overlay, project change and Save As, Review Changes paste
steps, and Sync racing a CLICK save.

## Small follow-ups (nothing)

These are step 4 of the order. They go in small branches that group the items by file.

- The build writes `csv/analog_inputs.json`, and nothing reads it now that tag apply diffs with
  `nicknames.pyrung.csv`. Only tests call `read_analog_inputs`. Remove both, and the line about the file in
  `services/AGENTS.md` (nothing).
- **The tag baseline.** `tag apply` diffs `src/plc` with the `nicknames.pyrung.csv` of the build that wrote it,
  through `pyrung.click.export_project_nicknames`. At each pyrung pin, run tag apply on a
  workspace that the previous pin built, with no edits. It must stage nothing.
- A move of a workspace to another drive (**Move or Rename...**) copies on the Tk thread, so ClickNick does not
  respond until a large workspace is copied. Move the copy to a thread, with a progress notice. The move holds
  the `workspace_writing` lock on both folders for the whole copy, so a build or backup meanwhile raises
  `WorkspaceBusyError`.
- If the paired workspace's folder was deleted, not moved, a build stops with a message, and there is no way to
  make a new workspace until the user connects to CLICK again. **Set up this PLC** stays hidden while the pairing holds. Offer
  **Set up this PLC** from that message, without dropping the pairing on a drive that is only disconnected.
- Messages name "Workspace > View/Setup Workspace" without the menu label's "...". Write
  `Workspace > View/Setup Workspace...` in each, as `services/project_workspace.py` already does. The others are
  in `services/workspace_mirror.py`, `workspace_controller.py` and `views/add_plc_dialog.py`.
- A damaged `project-sidecars.json` stops every offer to add a PLC to the folder for all PLCs, and its message
  says to repair or delete the file. Deleting it forgets every workspace outside that folder, so the next connect
  can offer a second one for such a PLC. Offer a safer repair, such as rebuilding the file from the sidecars
  that ClickNick can find.
- One ClickNick version drops what another wrote. A 0.30.0 ClickNick that saves `settings.json` drops
  `workspace_home`, and `remember_project_sidecar` drops locator keys that it does not know. Carry unknown keys
  through. The locator's read-modify-write also takes no lock, and the `plc_names` backfill now runs it at
  connect, so two ClickNicks that write at once can lose one change. Retry when the file changed since the read.
- `AppSettings._save` writes over a `settings.json` that it could not read, which loses the other settings and
  the workspace home. Refuse that write, as the locator does.
- The ScrWatcher's retry for files that vanish and come back unchanged: it can queue one build too many, and it
  covers neither SC_.mdb missing at a lookup nor a locked Scr file. The analysis then stays failed until a save or
  retry (`_on_files_returned`, `_analysis_paths` in `connection_session.py`).
- Export Stripped Project does not notice a change to SC_.mdb during the export.
- `silenced()` in `ladder/codec_warnings.py` changes the warning filters of the whole process. If another thread
  overlaps it, warnings can stay hidden on stderr for the rest of the session.
- Review Changes, at the smallest width with the card closed: when a grey label is hidden, nothing shows that it
  is. Its text is only in the card's notes, and the "N notes" button is hidden too. Count hidden labels in
  `_note_count` (`views/review_step_card.py`), or keep "N notes" in view while a label is hidden.
- Value marks: renumbering a timer (T1/TD1 to T2/TD2) marks the whole box. laddercodec refuses each one-field swap,
  because the two fields must match. Test linked fields together (`_changed_values` in `services/rung_diff.py`).
  Counters (CT/CTD) likely do the same.
- Value marks: two changed values on lines next to each other overlap by 2 px and look like one block. Clip each
  mark to its own line (`drawing.py`, the value band).
- Value marks: a constant's type badge comes from another field (`Field.partner`). It can change with no mark, as in
  Copy(1, DS1) to Copy(1, DF1). This covers Copy Src, Fill Src and Search's value (`ladder/boxes.py`).
- `test_tab_reaches_each_bar_in_turn` fails now and then because Tk can't read its own `focus.tcl`. It passes when
  run again.
- Review Changes' strip on CLICK's ladder: if a window covers CLICK's ladder at the strip's first read, and
  CLICK 4.00 draws column AF (the coil column) wider for coil text, the strip runs into AF until you move the
  window (`services/review_strip.py`).
- Saving **Check selection** writes the workspace's `pyproject.toml` without the workspace lock, while a build can
  rewrite the pyrung entry in the same file. One of the two writes can be lost. Take `workspace_writing` in `save`
  (`services/program_check_selection.py`).
- Switching the Simulator from workspace A to workspace B can write A's settings over B's `simulator.toml`
  (`use_workspace`).
- When `src/plc` still uses `Timer.clone()`, `@udt` or `@named_array` after the move to pyrung 0.24, say what the
  build, `check` and the Simulator report, and make the message name the class form.
- The Address Editor sets its filter notice only in `_apply_filters`. When a build finishes, it recomputes
  neither the notice nor the rows, so a notice can name a rung that the new build no longer has.
- Waits on pyrung. A user moves a linked nickname to another address in CLICK and leaves its
  `[link=..., on_delay=...]` comment on the old address, which then has no nickname. After a RUN Time Edit, the
  Simulator drops the link, and its delay with it. ClickNick shows no notice. pyrung's nickname reader reads
  `link=` only for a row that has a nickname, so the generated tags.py gives the slot a comment and no link.
  pyrung's session ruled on 2026-12-09 that the fix is pyrung's: its reader will read `link=` from the comment of
  a slot with no nickname. Until then ClickNick keeps the "unlinked" drop hidden (`_DECLARED_NO_LOSS` in
  `services/program_carry.py`). Once ClickNick pins the pyrung release with the fix, check that
  `linked_feedbacks` (`services/link_annotation.py`) agrees with pyrung, and remove the xfail mark from
  `test_moving_only_a_linked_nickname_leaves_the_link_on_the_comments_address`.
- ClickNick's to fix (`plan_carry` in `services/program_carry.py`). A user swaps the nicknames of two
  addresses that have link comments, leaves the comments, saves in CLICK and clicks RUN Time Edit while both
  enables are on. Both delays end at the write, and both feedbacks turn on at once. The two names still declare
  links in the new program, so `plan_carry` plans no move for either coil (`feedback in linked`), and pyrung
  carries each coil by name. pyrung carries a coil only if its enable and trigger are the same as before
  (`Harness._coil_wiring` and `_seed_bool_state` in pyrung's `core/harness.py`). Here each name now reads the
  other enable, so pyrung settles both coils as if their enables had been on for a long time. The fix: let a
  coil follow its name only when the name's new link reads the same enable. Otherwise plan the move onto the
  address's new name, as `plan_carry` does for a name that the new program does not link. `linked_feedbacks`
  then has to return each name's enable as well. The check
  `test_swapping_only_the_nicknames_leaves_each_link_on_its_comments_address` is marked xfail until the fix.
- The Simulator has no way to clear the PLC data file once you pick one.
- A bad PLC data file picked while the Simulator is off shows no message until Start.
- A failed program write shows no banner while a build runs.
- Review Changes, part 2 of layout B2: a list at the left with each program and its steps, and a box to take or skip
  each one. It replaces the program list, the ◀ ▶ buttons and Take this difference. The layout and the images
  are in `../clicknick-wt/buildbot/jobs/review-redesign/` (`RESULTS.md`, `layout-b2.html`).
- `reopen_rejected_edit` in `views/dataview_editor/panel.py` still opens its "Invalid New Value" box from
  `after_idle`. A layout that calls `update_idletasks` runs idle callbacks, so the box can open in the middle of
  the layout. Open it from a timer (`after`), as `_warn_rejected_pastes` does.
- Open question: should closing Review Changes ask, when a copied step has not had **Next**? It does not ask. The
  next window does not know about the copy, so it can offer the same paste again.
- These parts of `app.py` are candidates for a later split: the Tools and Repairs menu actions, launching
  Review Changes and Compare with, `_export_pyrung_project`, and the unused `_check_odbc_drivers_and_warn`.
- `jobs/hw-round/hw_write.py` and `jobs/fill-binary/fill_write.py` import `rung_fingerprint`, which ClickNick
  removed. Their decode step reports "aborted" after the write.
- The workspace pairing is read once, when the connection session opens (`load_workspace_pairing`,
  `connection_session.py:341`). If CLICK rewrites Project.ini after the window title changes, or the PLC is
  renamed during the session, the new project pairs with the old PLC's workspace, and builds write into it. A
  search of `src/` on 2026-11-29 found no build step that checks the sidecar's PLC name. The user check "File >
  Open or Save As: Project.ini before or after the title" (App lifecycle) says which case is real. The fix: pair
  again when Project.ini changes, or refuse a build whose sidecar names another PLC.
- `DapService` takes `on_output` (`services/dap_service.py:82`), but the session builds it without one
  (`simulation_session.py:2202`). pyrung's output events are dropped, and the Console never shows them.
- A Yes in the close prompt saves through `store.save_all_changes()` (`data_session.py:141`) but does not call
  `record_sync`, which only `_on_editor_synced` (`app.py:674`) calls. That save is missing from "synced since
  CLICK last saved" if the connection session outlives the data.
- In the Data View Editor, a nickname that is also an address resolves two ways. With the nickname `DS5` on
  DS100, the Nickname box inserts DS100, but typing `DS5` in the address cell gives DS5, because
  `_display_address` (`views/dataview_editor/panel.py:82`) tries the address first.
- Save to a CSV file writes only pyclickplc's six columns (`format_csv`, `data/data_source.py:338`). Any other
  column in the user's file is lost. Say so in the help, or keep the columns.
- When the CLICK window is not focused, a project change with a cell mid-edit shows "Cell Being Edited" and
  then "Project Changed", one after the other. One message would be clearer.
- The connection watch waits only while `DataSession.close` asks whether to save (`confirming_close`,
  `data_session.py`). During the Data View Editor's own close and tab-close prompts, and during the Address
  Editor's close prompt, the watch can still handle a window close or a project change and close the data.
  While the watch waits, it records a title that names no project (`project_unloaded`), but it does not record
  a title that names another file. Suppose CLICK shows another project and then the first one again during the
  question, with no title that names no project in between. Then the watch never handles the change. Read from
  the code. No one has reproduced either case.
- A Sync delete still acts on the whole row. Suppose the user clears the last content of a row, and CLICK
  writes another field of that row between Sync's fresh read and its write. The delete then removes CLICK's
  value. The fix that made Sync write only the changed fields found this.
- The Data View Editor keeps out of a closed CLICK window's DataView folder only after the connection watch
  sees the close (`DataSession.closed_click_folder`). The watch ticks every 100 ms, so a save in that gap still
  writes into the folder that CLICK deletes. A native folder dialog may also stop Tk's timers, so a later tab
  in the same Save All could miss it. Read from the code. No one has reproduced it.
- After a switch to another CLICK window, the status line shows nothing about the first window's redraw
  (`ConnectionController._start_redraw`). If that redraw followed a Data View save and CLICK was busy or the
  redraw failed, the user is not told that CLICK will close without asking to save. The same holds when the
  user picks another window while a close prompt is open: the close prompts' redraw (`redraws_held`) is then
  for a window that is no longer connected, and it is dropped.
- With Tools > Redraw Ladder in CLICK > Auto on Sync off, a later Sync's status line replaces the one that told the user to save
  the project in CLICK after a Data View save.
- A redraw request that waits for a running redraw (`_redraw_pending`) is dropped when ClickNick closes or
  connects to another window. The close prompts' redraw (`redraws_held`) waits like that if a redraw that
  started just before them is still running. Read from the code. No one has reproduced it.

## 9. The undecoded marker

laddercodec replaces a rung that it cannot decode with a marker rung. The marker rung has the comment
`UNDECODED: CLICK rung N, row R: <error>` and one `Undecoded` instruction that acts as End (Return in a
subroutine). The rung and the row count from 1. The comment leaves out `, row R` when no row is known. When
decoding stopped at the rung, the comment ends with `; decoding stopped, so this marker stands for CLICK rung N
to the end`. `encode()` refuses the marker. `write_csv` also writes a marker in place of a rung that no CSV cell
reads back as CLICK holds it, such as a text compare that reads two ways.

The marker work through #184 is merged (see Shelved). These cases and follow-ups are on the shelf, except the ones below.

pyrung 0.26.0 adds a second marker, `as_drawn(...)`, for a rung that CLICK's Syntax Check refuses (#272). ClickNick
reports both kinds as a `ProgramStop` (`services/analysis_service.py`). Follow-ups:
- Draw an `as_drawn` rung's rows in the rung picture of Review Changes (waits on laddercodec drawing the marker).
- Say at build time where the program stops, such as "stops at rung 12" in the Workspace group. Today only the
  Simulator, Check Program, `clicknick-cli check` and the Address Editor's filters say so.

- Follow-up, which needs no pyrung release: a Simulator write after a CLICK save waits about 0.8 s for the
  read of `src/plc` (`read_program_stops`). The worker's Python start and its import of pyrung take most of
  that time. pyrung's reload alone takes about 0.035 s. The builder of #184 measured both
  on 2026-11-25. A write skips the read only while `src/plc` has not changed since the last read, and the
  build of a CLICK save writes `src/plc` again. The fix to try: take a snapshot of `src/plc` right after the
  analysis build writes it. While `src/plc` still matches that snapshot, take the stops from that build
  (`AnalysisService.program_stops`) and do not read. The coordinator asked for this bullet on 2026-11-25.

## 10. Recording, ClickNick side (waits on pyrung's recording core and console commands for every change)

Plan 1, step 4. pyrung, ClickNick and the VS Code extension release together.

- **Console commands for every change:** the panels send console text for every action that changes state
  (switches, analog values, forces, mode, step, speed, links). Reads stay structured requests. Delete ClickNick's
  structured requests for those actions, its `echo` of panel actions, and the Console pane's `;` split
  (`ConsolePanel._submit_command_text`, and the `autoreload` and `reload` refusals that rely on it). The program
  write stays `pyrungReload` with its carry plan, and launch and terminate stay structured
  (`scratchpad/visual-simulator-design.md`). `dap_service.py` still matches pyrung's `Unsupported command`
  text, which pyrung 0.17.0 kept. Remove that match with the structured requests.
- **Recordings on every CLICK save:** run them after the build publishes, off the Tk thread (on the build
  worker), and only in a permanent workspace.
- **Right-click "Assert this".**
- **Setup prompt:** starting a recording in a project that is on the temporary workspace opens the workspace
  setup, so that recordings land in a workspace that persists. If the user declines, nothing is recorded. A
  window that was never saved has no Project.ini and so no PLC name. In that case the prompt says to save in
  CLICK first.
- **Names and renames:** recordings hold names (the nickname, or the display address where there is none).
  The rewrite happens at the build that first carries the new names, which follows a Sync or a CLICK save,
  whatever made the rename. It never happens at edit time. At that build, ClickNick builds the old-to-new map
  from the old and new address-to-name maps. Then pyrung's rename function rewrites the recordings, before they
  run. A name that still exists is left alone, so a swap rewrites nothing. A name that is gone becomes whatever
  now names its old address (the display address if the nickname was deleted). `plan_carry` already builds
  these maps.
- **Where recordings live:** a permanent workspace is `<folder>/<PLC name>/`, with each space in the name as
  `-`, when the user chose one folder for all PLCs, or else the folder that the user picked. It holds a
  `.clicknick.toml` sidecar. ClickNick finds it through `%LOCALAPPDATA%\ClickNick\project-sidecars.json`, by
  the PLC name in Project.ini and the project file names that the sidecar records. A rebuild replaces only
  `csv/`, `src/plc`, `nicknames.csv`, `project_to_csv.py`, `run.py`, `AGENTS.pyrung.md` and `README.pyrung.md`,
  and it deletes `csv_output/`. Anything else is created only when it is missing, so a recordings folder
  survives rebuilds and the mirror copy. ClickNick deletes the temporary workspace
  (`CLICK (hwnd)\pyrung_project`) when the window closes.
- Remove the Console pane's refusals of `record` and `replay` (a3f84e1, f1b1471) once ClickNick's write and
  name mapping cover them.

## Shelved

Sam ruled on 2026-11-28 that only wrong output or a crash, in a form that people actually write, gets fixed now.
Every other CLICK edge case goes on this shelf. When unsure, shelve it. A shelved item gets no fix, no PLC round
and no question to Sam. The shelf is reviewed once the current roadmap is covered.

- CLICK 3.43 and 2.x write Address.csv in an unknown encoding. `read_mdb_csv` reads only UTF-8 with a BOM, so a
  cp1252 file with a non-ASCII nickname or comment raises `UnicodeDecodeError`. Export from those versions after
  the branch `probe/click-export-mdb` merges with the runner's CLICK 3.x support.
- laddercodec's PLC runs B and C need distinct live X inputs on the conformance PLC, from an input override. The
  cases are not written down in the roadmap. See `../clicknick-wt/buildbot/jobs/runner-batch2/PR.md` and
  `../clicknick-wt/buildbot/jobs/next-pins/LEDGER.md` (2026-11-21, laddy).
- Which X point is the 17th element of a Send or Receive that starts at X001? Only a running PLC shows it.
- pyrung's Y gaps in slots 2 to 8, and `fc15_y_gap` in slot 1, drive outputs on the PLC. The run that skipped
  `fc15_y_gap` was `make test-conformance PLC=<ip> GROUP=modbus_raw` with `PYRUNG_CONFORMANCE_OUTPUTS` unset. Set
  it to run them. See `../clicknick-wt/buildbot/jobs/hw-round/RESULTS.md`.
- The rule behind the digits that CLICK prints for a DF near 1e30. Write DF values near 1e30 to the PLC, and read
  back what CLICK prints. The digits that a Math instruction keeps for values near 1E+38 are in
  `../clicknick-wt/buildbot/jobs/math-real-open/live/TABLE.md`.
- A real Tab key press or a Ctrl+V paste into a comment in the Address Picker. The runner sends only window
  messages.
- Copy's destinations use `ANY` in `detection/window_mapping.py`. Autocomplete offers X, T, CT, SC and XD for a
  single Copy's destination, and YD too for a Block's, which CLICK's Address Picker greys there.
- The notice about an unreadable rung in a subroutine uses pyrung's name for the subroutine. When main does not
  call the subroutine by name, pyrung uses the CSV file name, which differs from CLICK's name after `_slugify` or
  a " (2)" suffix.
- Review Changes names a subroutine that is only in CLICK by its CSV file stem in the delete step, and
  `rung apply` does the same in its "only in CLICK" line. The stem differs from CLICK's name for the reason above.
- Review Changes refuses nothing when the folder's main.csv calls a subroutine that the folder lacks. It offers to
  paste main with the call and to delete the subroutine. For a folder that is not the workspace's, pyrung refuses
  to convert the CSVs to source.
- CLICK can save the PLC data file with unclear Text values between the session's read and pyrung's launch read.
  pyrung then skips those addresses, and the session ignores pyrung's `skippedAddresses`, so no notice shows.
- With TXT4 and TXT5 both empty side by side, the Simulator's "next to an empty Text address" message does not
  match the line in the user's file.
- `read_mdb_csv` reads a blank DataType as BIT, and `mdb_operations` reads it as the bank's type. If CLICK wrote a
  blank DataType, Save As CSV would write a file that ClickNick then refuses.
- `AnnotationService.recompose_comment` (`services/annotation_service.py`) strips the spaces at the ends of a
  comment's free text, though Sam ruled on 2026-11-18 that a comment keeps them. Edit Annotations,
  `clicknick-cli tag` and the Simulator's links rebuild a comment with it.
- The help does not say that CLICK's CSV import drops the spaces at the ends of a comment, so a comment that
  keeps them in ClickNick loses them when the user imports ClickNick's CSV into CLICK.
- cp1252's five undefined bytes, 0x81, 0x8D, 0x8F, 0x90 and 0x9D. CLICK stores U+0081 and exports it as the byte
  0x81. ClickNick and pyclickplc refuse it, and Python's cp1252 cannot read such an export.
  See `../clicknick-wt/buildbot/jobs/runner-batch2/RESULTS.md`, J2.
- CLICK writes a Text initial value of a bare space unquoted, and its own import of that file stores NULL. Check
  that pyclickplc reads that line. See `../clicknick-wt/buildbot/jobs/runner-batch2/RESULTS.md`, J3.1.
- If the user writes a loop in place of `undecoded()` and keeps pyrung's placeholder for a lone `next()`, the
  exported folder holds an empty rung there. While CLICK's copy holds the unreadable rung, Review Changes refuses
  that program and names the placeholder as an empty rung. After CLICK's copy reads cleanly, Review Changes would
  propose the placeholder as an extra empty rung after the loop. No one has checked that second step.
- A readable `for()`, an unreadable `for()` inside it and the two `next()` rungs (saved as `-S---M`: S is the
  stand-in and M the marker) stay refused. The refusal also says "Add the for() rung in CLICK", which CLICK
  already has. It would build if ClickNick wrote a stand-in for the readable inner `next()`, which it can pair
  only while the unreadable rung still shows its `ForLoop`.
- Drop the empty stand-in rung that a For loop still needs (`_replace_unreadable`, `is_stand_in`, and the
  refusals in `prepare_rungs_load` and `_placeholder_refusal`). pyrung's roadmap plans a marker that stops the
  scan only when a scan reaches it, which would let pyrung accept the marker inside a loop. pyrung 0.18.1 already
  reads the marker, and `program_save` writes it outside a loop since #182.
- After the stand-in goes, check again that Review Changes' whole-program paste (`ProgramChange.merged` when
  CLICK's copy is unreadable) refuses a marker, and that the legacy-encoding record still names the rung.
- `ProgramChange.dropped_unreadable` (#184) cannot tell an unreadable rung's logic from another rung. It misses a
  dropped rung when the user adds another in its place: CLICK `[R1, M, R3]` against the folder `[R1, NEW, R3]` is a
  1:1 replace, and `[R1, R3', R4new]` is a 2:2 one. It refuses wrongly when the user writes the logic in place and
  deletes a rung next to it: `[R1, M, R3, R4]` against `[R1, L, R4]` is a 2:1 replace. A whole-copy finding
  (`rung=None`) beside a marker makes every rung unequal, so a rung added anywhere hides a deleted call.
- Make Review Changes refuse before the first step when CLICK's copy is readable, so that CLICK is never left half
  pasted. Today the earlier steps paste, and then `prepare_rungs_load` refuses the step that holds a marker, a
  comment that starts with `UNDECODED comment:`, or a rung that needs CLICK v4 (`NeedsClickV4Error`). The new
  refusal would count only the rungs that the copy would really take.
- A move to laddercodec's `write_bundle` changes a subroutine's file name. It strips the whitespace at both ends of
  the name and refuses two names that differ only in case, a control character, and the names that
  `check_program_name` refuses. ClickNick's `program_stem` (`ladder/program.py`) also collapses runs of spaces and
  strips dots from the end, and `_dedupe_filename_stem` adds " (2)". A subroutine whose name has two spaces in a row
  or a trailing dot would get a new file name, and Review Changes would compare it as a removed program and a new one.
  Review Changes' strip names a program by the same stem, so two subroutines whose stems clash at " (2)" with no saved
  record can name the wrong one. CLICK refuses two subroutine names that differ only in case (GUI-036). Nobody has
  tried `Foo.` and `Foo` in CLICK.
- laddercodec's `read_bundle` returns main first, then the subroutines sorted by name with case ignored.
  `list_program_bundle` and `rung_diff.load_bundle` list the subroutines first and main last, so that Review
  Changes pastes the subroutines before main's Call instructions. A move would have to keep that order.
  `write_bundle` writes main with `stop="end"` and each subroutine with `stop="return"`, as `program_save` does.
- On a Windows whose ANSI code page is not 1252, what does CLICK hold and export for `ł` or `Ж`? ClickNick flags
  both, because it keeps cp1252. CLICK turned one emoji into `??`, which fits a conversion through the system
  code page. Changing the code page needs a reboot.
- After you delete all rungs, empty rungs are on screen. Is one of them selected for Ctrl+V, or must the text of
  Review Changes' step say to click the first empty rung? Sam wrote on 2026-11-16: "there are always empty rungs".
- CLICK v2 and v3 only: autocomplete's map for their dialogs is inferred from v4. In an Out, Set or Reset, does
  CLICK refuse X, T and CT (ClickNick no longer offers them)? In a Receive or Send, do the master address
  (Receive's `Edit20`, Send's `Edit16`), the flags and the exception field get the popup? ClickNick offers every
  function code's banks there.
- On a non-English Windows, does the redraw after a Sync complete? The live runs were on an English Windows.
  ClickNick recognises the Open dialog and its Cancel button by their control ids and the three import modes, so
  Windows' own "Open" and "Cancel" can read otherwise. It assumes that CLICK's mode names ("Merge (Project
  priority)", "Merge (File priority)", "Delete Existing") are English on every Windows.
- When one of CLICK's dock panes is floated (Navigation, Output, Instruction List), CLICK's process shows another
  top-level window. Does every redraw, **Tools > Redraw Ladder in CLICK > Now** included, then report CLICK busy? If
  so, which window classes should the redraw tolerate besides the main window and tooltips?
- CLICK can hold a Modbus TCP address with leading zeros, such as `010.002.003.004`, after an earlier paste.
  laddercodec 0.5.0 reads it as `10.2.3.4`, so Review Changes no longer lists that rung, and CLICK keeps the padded
  bytes. Does a Send with such a pasted address connect to 10.2.3.4 on the PLC? If not, laddercodec needs a
  legacy-encoding finding for the padded address.
- The connection watch treats a non-empty title of CLICK's main window with no `- name.ckp` as CLICK unloading the
  project, so the next project that the title names is a project change, even with the same file name. Nobody has
  checked this against the titles of CLICK 2.60-3.x, an online CLICK, or a project saved in capitals as `X.CKP`.
  `parse_click_filename` matches only a lowercase `.ckp`, so ClickNick does not list a window whose title names
  `X.CKP`, and a connected window that shows `X.CKP` after a Save As is treated as unloaded. Matching without case
  needs more than the regex, because `project_name` and two other places strip only a lowercase `.ckp`.
- In Program > Edit Rung Comments, type `a → b`, then `中` through an IME, then `😀`, each in a rung of its own.
  Save, close and reopen the project. Does the editor show →, 中 and 😀, or `?`? The runner's WM_CHAR test gave `?`
  for each, and no one has typed them by hand. A pasted RTF escape survives: CLICK kept a pasted → through an
  edit, a save and a reopen. The answer decides whether laddercodec must also read the form that CLICK writes for
  typed text, such as 中 as GBK bytes in a SimSun font.
- Does CLICK's comment editor write an accented Western letter such as `é` in a charset-0 font or as a `\u`
  escape? laddercodec reads both forms in full. It reads only part of a comment that holds `é` as a byte in a font
  of a charset other than 0 or 134. The 0.26.1 CHANGELOG tells you to replace such a comment with ASCII text. If
  CLICK writes `é` in one of the two forms that laddercodec reads, that advice can allow accented Western text.
- In CLICK, click rung 1's number and press Ctrl+Shift+End. Is every rung shaded? The runner saw it select every
  rung, but no person has pressed it. If yes, Review Changes can name Ctrl+Shift+End in the text that says to
  delete a whole program before the paste.
- In CLICK, delete a subroutine that the main program still calls. Does CLICK refuse, warn, or delete it and leave
  the Call in main? Review Changes tells you to remove every call from main before you delete a subroutine, and
  says nothing about what happens if you don't.
- CLICK's **Export Nicknames** left out a nickname that ClickNick wrote, before 0.26.0. If it happens again, note
  the CLICK version, and whether the project was saved or reopened before the export.
- A control character in a nickname or address comment may stop CLICK from opening the project. An LF in a TXT
  initial value makes CLICK show "Encountered an improper argument." on open, and 1Ah makes it show a GUI-285
  box. Put a control character in a nickname or comment, save, and open the project in CLICK. Untested. See
  `../clicknick-wt/buildbot/jobs/plc-questions/b32/RESULTS.md`.
- On an X, SC or SD row that loaded with an error, `has_reportable_error` hides the row's other errors. In CSV
  mode a comment such as "x→y" on such a row makes the save raise `ValueError` from `format_csv`.
- CLICK 4.00 exits about 0.6 s after OK on a Shift Register `C1..C 1` (a space in the end address).
- CLICK 4.00 saved no Timer preset for `DS 1` (no 0x606A tag in the saved rung), but kept a Counter preset
  `DS 1`. Paste a Timer with preset `DS 1`, save, and decode the saved project. See
  `../clicknick-wt/buildbot/jobs/save-cases/RESULTS.md`.
- Write a non-cp1252 nickname or comment (`Ω`, `中`) into SC_.mdb, open the project in CLICK, and see what CLICK
  shows and exports. The runner has no step for this, because an import goes through CSV and converts.
- Does Delete in CLICK remove every selected rung? Review Changes' delete texts depend on it. Sam confirmed on
  2026-12-03 that Shift+Down selects several rungs.
- `--resume` of the runner restarts at a case that crashed CLICK, so a case that always crashes uses all 5 tries.
  Run `risky_counter` cases 3 and 4 or `risky_fill` case 13. See `../clicknick-wt/buildbot/jobs/dialog-grids/`.
- The runner's `try` picks each list once, before the fields. A case that picks FC16, sets Word Swap, fills the
  fields, picks FC06 and presses OK cannot be run, so no one has seen whether the save keeps Word Swap. This is
  laddy's Send case 10 of 2026-11-18.
- The runner's `paste` cannot copy a pasted rung back to the clipboard, and cannot reopen a pasted instruction's
  dialog and press OK with no edit. The plain Copy across text question (DF21 to TXT101, DF429 to TXT851, TXT851
  to DS4174) needs both. See `../clicknick-wt/buildbot/jobs/copy-txt-paste/`.
- A Math formula for which pyrung raises its Math-order `UserWarning`: ClickNick shows the user no warning.

## Open user checks

Sam's checks in CLICK. None blocks a release. Before a tag, Sam gets a short smoke test, and what the rest
find goes into bugfix releases. Items marked (4b) a mock
can automate. Items marked (runner) the runner can answer. When a check is walked or automated, delete it.

### Address Editor and store
- Fill Down / Add Block T1..TD5, then Sync.
- Block rename over T/TD, then Sync.
- Colour-only change on T with an untagged TD.
- CLICK comment edit + quick rename in ClickNick + Sync.
- Remove Block leaves 'Fill' (no leading space).
- Edit two nicknames, let CLICK save one first, Sync -> "Synced 1 changes", main window "1 tags synced".
- Edit a nickname, save the same in CLICK, Sync -> "CLICK already has these changes. There is nothing to write."

### Database helper messages (Sync without Access ODBC)
- Not a check in CLICK. Sam decides the wording. `src/clicknick/utils/jet_sidecar.py` line 95: when the changes
  that a Sync sends come to more than 8 MB, the Sync fails with "There are too many address changes to save at
  once." The message gives no advice. Only the Jet path has this cap, because `MAX_REQUEST_BYTES` appears only
  in `jet_sidecar.py`. Installing Microsoft's Access ODBC driver avoids it. Should the message say so, or give
  other advice?
- `jet_sidecar.py` line 121: the database helper stopped answering during a save. The message says that
  ClickNick cannot tell whether the changes were saved. After this failure, the Address Editor still shows the
  edits as not synced. If the user chooses the same CLICK window again in ClickNick's window list, does
  ClickNick read SC_.mdb again and show which edits reached it? If so, the message can tell the user to do
  that.

### Tag Browser, Dataview, Overlay
- x1 / XD0u from the Tag Browser.
- Dataview save-over prompt (CLICK wrote the .cdv since load).
- Data View open in CLICK 2.60 and 3.x, opened from the project's list: save it in the Data View Editor -> the
  warning names it. The class `TfrmDataView` and the title `Data View -[<stem>]` were seen only in CLICK 4.00,
  in the window that Import Data View leaves open. The redraw then reports CLICK busy, because that window is
  open. Check that the status line and the warning read well together.
- Overlay: Esc, click away, click back, Enter on a nickname, empty Enter in the Address Picker.

### App lifecycle
- Stop, then open another project in CLICK -> monitoring stays off.
- CSV loaded, then Save As in CLICK -> CSV stays loaded.
- Close ClickNick with unsaved edits -> prompt; Cancel keeps it open.
- Start ClickNick with CLICK open -> Select Window box shows the project.
- Unsaved Address Editor edits, CLICK File > Save As -> "Project Changed": Yes, Sync -> edits in the renamed
  project (Address Picker); open editor shows the new project name.
- Unsaved edits, open another project in the same CLICK window -> No -> new project loads clean, its nicknames
  untouched.
- Unsaved Dataview edit + Save As -> one Keep question -> Yes, then save the Dataview -> .cdv under the renamed
  project.
- Unsaved Dataview edit + File > Open another project in the same window -> No -> the other project's .cdv
  untouched.
- A cell mid-edit with CLICK focused, then change project in CLICK -> the Keep question still appears.
- Two CLICK windows, connected to the second -> Load Ladder CSV to Clipboard pastes in the second; not
  connected -> refuses.
- Save As with unsaved edits, Keep -> open Address Editor and Dataview titles show the new name; an `input:`
  filter works once the new build finishes.
- File > Open or Save As: Project.ini before or after the title. (runner) Does CLICK rewrite SC_.mdb and
  Project.ini before the window title changes, or after? The workspace pairing item in Small follow-ups
  depends on it.

### Live CLI and workspace
- `clicknick-cli tag apply` + Sync on a row with block tag + text -> comment text and block tag kept.
- `tag apply` on an unedited workspace leaves analog inputs alone (no `[external]`).
- (runner) A retentive DS with Initial Value 5: does a CLICK ever start it at 5? Runner round b44, with the
  download's default settings, showed that a CLICK keeps the register's value and does not apply the stored
  Initial Value, at Write Project into PLC and at the STOP to RUN that ends it. Still untested: the option to
  initialize retentive memory, a STOP to RUN with no download, and a power cycle. If any of them applies it,
  tell the pyrung session.
- Workspace setup refuses when both workspaces' src/plc hold edits, naming both.
- `clicknick-cli get/set` by workspace tag names.
- **Where New Workspaces Go:** with Documents moved to OneDrive, the dialog's default folder is
  `ClickNick` in the OneDrive Documents folder. At the default window size, look at how the dialog and the
  Workspace group's new reason line wrap, and whether the line crowds the buttons.
- In CLICK, File > Save As under another file name, with the same PLC name: ClickNick asks once whether to use
  the same workspace, and after Yes the next connect does not ask again.
- The "Add PLC ... to your workspace folder?" question: its text and wrapping in the real message box. With a
  USB stick removed, and with a network share offline, the Workspace group names the drive or share to connect.
- (Sam) The main window's status bar at the default window size: how a long message is cut off, and its
  tooltip.
- Choosing one folder for all PLCs showed no add question for Sam (branch offer-on-choice). Open Workspace setup
  on that project and read **PLC name**. If it says "None", the project had no PLC name, and 0.30.0 offered
  nothing for such a project. The branch asks for the name in the same question.
- The question that asks for a PLC name and whether to add the PLC: answer Yes in a project with no name, save
  in CLICK, and check that CLICK's System Configuration shows the name.
- Workspace setup's three groups at the default font size, with a long OneDrive path. Check how the paths wrap,
  and the **Folder:** line in the main window's Workspace group.

### Review Changes
- Whole copy with no comparison: wording says delete the program's rungs first; refuses to copy while
  disconnected.
- Re-export that changes already-pasted rungs -> program copied whole.
- Whole program with a skipped legacy-encoded rung -> stepped through instead.
- Zero-rung program under Whole program: delete all its rungs in CLICK, Next -> matches the folder.
- Unsaved paste then a re-export taking it back: delete all rungs + paste whole -> CLICK holds the new export.
- Paste a step, Sync in ClickNick, back to Review Changes -> goes on from the paste.
- Next without pasting, then save in CLICK -> that program is a step again.
- Ctrl+C check: in a step that replaces rungs 2 to 4, click rung 2's number, press Shift+Down twice and press
  Ctrl+C -> the card says "Selection matches rungs 2 to 4". Ctrl+V then pastes the new rungs.
- Ctrl+C check: select one rung too many and press Ctrl+C -> the card says "one rung too many" and names it.
  Ctrl+V in CLICK then pastes the rungs that you copied, not the new ones.
- Ctrl+C check on a new empty rung: press Insert, add one rung, click its number and press Ctrl+C -> the card
  says "Selection is an empty rung". If it says "does not match", ClickNick does not read CLICK's empty rung as
  empty.
- Ctrl+C check with only the cursor in a rung's logic, not on its number -> what does the card say? CLICK may
  copy the rung, one cell or nothing.
- Ctrl+C check that includes main's End rung -> the card names the End. If it says "does not match" with no End,
  CLICK leaves the End out of a copy.
- Ctrl+C check of a rung with a Math, with Show Nicknames on in CLICK -> the card says "Selection matches" or
  asks you to check by eye. It must not say "does not match".
- The strip on CLICK's ladder with Windows display scaling at 125% and at 150%, and with CLICK on a second
  monitor -> it sits in the row of column letters and ends before AF.
- The strip with your own CLICK in normal use: tiled, cascaded and maximised program windows, a zoom with
  Ctrl+wheel, another window over CLICK -> it follows the program that the step names and hides when covered.

### Simulator (all 4b, a "save in CLICK" being a regenerated mock project)
- Save in CLICK while the simulation runs -> notice; nothing changes until you choose.
- In RUN: RUN Time Edit keeps values/timers/forces; Stop and Write keeps retentive, clears the rest, keeps
  forces.
- In STOP: Write.
- Edit workspace src/plc -> "ladder source changed" notice with the same choices.
- A save pyrung can't convert -> old program keeps running, notice gives the reason.
- Restart -> back to power-on values (or the PLC data file), switches/forces/bench links and mode restored.
- Console unforce/restore during a CLICK save build are kept.
- In STOP, Write leaves the simulation in STOP.
- Console: `reload` works (RUN Time Edit in RUN, Write otherwise); `autoreload` is refused.
- RUN Time Edit after a save that renames a tag: that tag's value starts over (pyrung keys values by name).
- Write while a bench on-delay link is timing -> timing carries on.
- Console commands typed right after `reload` -> refused while writing, then kept.
- CLICK save with a rung ClickNick can't read while the sim runs -> Write refuses, names the rung, old program
  keeps running. (Changes with item 9.)
- Move a nickname in CLICK onto an input that has its own bench change, then Write -> notice lists the dropped
  one; the moved link is kept.
- Rename a linked input while its on_delay runs (a bench link, and one saved in the input's comment), save in
  CLICK, RUN Time Edit -> the delay carries on; the notice reads well.
- Run a Console command right before RUN Time Edit -> the write waits or the command is refused, nothing lost.
- Close the Simulator while a Console command runs, reopen it, save in CLICK -> the Write buttons appear.
- Console `run 10m`, close the Simulator, reopen, save in CLICK -> banner shows the Console line, pane shows
  Stop; after Stop the Write buttons appear.
- "CLICK saved a new program" after Stage nicknames + Sync + paste + CLICK save: one Write click is enough now
  (fixed in 418a132); check the wording of any second notice.
- PLC Data... > Browse... a CSV from outside the workspace folder -> the dialog that asks Bug, Startup or Recipe,
  a name and a note reads well and fits its text. Open PLC Data... again -> the saved file shows under its kind,
  newest first. (Sam)

### Simulator planned reload (4b)
- With pyrung 0.15.2 installed: a write is refused with the "pyrung 0.16.0 or later" notice and offers Restart.
  (Needs a second environment.)
- A link saved in a comment: move only the nickname (comment stays) -> the link stays on the comment's address.
  The check `test_moving_only_a_linked_nickname_leaves_the_link_on_the_comments_address` is marked xfail until
  pyrung's fix (Small follow-ups). Delete this item when the check passes.

### Temp folder and Dataview
- Two CLICK windows open -> Verify checks only the connected window's .cdv files (listing already passed).
- CSV nicknames loaded + a Dataview edit, File > Open in CLICK -> the question appears; Yes keeps edits and
  Save writes into that window's DataView folder; No reopens the editor on the new project's dataviews, nothing
  saved.
- TMP/TEMP redirected to an 8.3 short path -> ClickNick still finds SC_.mdb and the DataView folder (the long
  path passed).
- CSV nicknames loaded, type in a Dataview cell without Enter, File > Open in CLICK -> the question appears.
- Save As in CLICK with kept database edits -> the Dataview Editor stays open with its tabs and Modbus
  connection.
- Type in a Dataview cell, switch to CLICK and back: closing the tab and the window each ask; Ctrl+S writes the
  typed address to the .cdv; closing ClickNick asks about the Dataview.

### Small fixes (4b unless noted)
- CLICK window closed, CSV loaded from its temp folder -> Dataview Open/Save As start in the last-used folder or
  Documents. (CLICK)
- CLICK window closed (temp folder deleted), Save on a tab opened from its DataView folder -> asks where to
  save. (CLICK)

### Export Stripped Project
- With many left-out rungs on a screen at 150% scaling, the long message shows its OK button.
