# Program analysis, backups and the workspace lock

These notes cover the analysis build (`connection_session.py`, `services/analysis_service.py`,
`services/scr_watcher.py`, `services/tag_names.py`), the backups of `src/plc`
(`services/project_workspace.py`, `services/workspace_mirror.py`), `rung verify`
(`services/rung_verify.py`) and the workspace lock. The services in this
folder never import tkinter (rule 3 in the root `AGENTS.md`). Other services have their notes elsewhere. The
table at the end of the root `AGENTS.md` names the file for each one.

The workspace's folders include `csv/` and `src/plc`. A build reads CLICK's program from its Scr*.tmp files
and the nicknames from its database, and generates the workspace again.

## Builds

- One build worker runs per connection. Requests made while it runs collapse into one follow-up build.
  `ConnectionSession.start_analysis` queues no build while one runs, because that build serves the request.
  The first call queues a build even if one is running. The running build may have read CLICK's files before the
  ScrWatcher existed.
- `start_analysis` makes the ScrWatcher, or points it at another folder, before it starts a build. If CLICK saves
  after that, the ScrWatcher starts another build. If the ScrWatcher cannot be made or moved, no build starts and
  the analysis is marked failed. The next call tries again. The session makes the ScrWatcher once. The
  ScrWatcher counts the addresses synced into CLICK's database since CLICK last saved. It also holds the count of
  staged rungs.
- A build reads CLICK's program once, for both the analysis and the workspace. If a Scr*.tmp file disappears
  before it is read, the build fails and the workspace stays as it was, apart from `BUILD_FAILED.clicknick.md`.
  If the files come back as they were, the ScrWatcher starts one more build and does not count a save. If
  ClickNick looked for the Scr*.tmp files and found none, the ScrWatcher also starts a build when they come back
  unchanged.
- When a build finishes, it replaces `csv/` and `src/plc` as a pair and records the generation last. So a
  workspace never holds `csv/` from one save and `src/plc` from another.
- A build keeps an edited `src/plc` when the `src/plc` that it generated is the same as the last generation
  (`is_last_generation`). CLICK's program and nicknames have then not changed since the last generation.
  Edits that the user restored from an older backup may have started from an earlier generation.
  The build then takes no backup and does not write the generation record. It keeps `nicknames.pyrung.csv`,
  because the stamp in the kept `src/plc` names that export. It keeps `csv_output/` too. It replaces the
  other generated files. This covers the build when ClickNick connects and the build after a save. Reload from CLICK
  passes `replace_edits=True`, and that build backs up and replaces the edits as before. When builds merge,
  the merged build replaces the edits if any of its requests asked.
- If a build fails before it replaces them, `project_dir` stays at an earlier save (`project_is_current` is
  False). Review Changes then has nothing to compare with.
- That build also writes `BUILD_FAILED.clicknick.md` (`BUILD_FAILED_FILE`) at the workspace root, with the error
  that the Workspace group shows (`_record_build_failure`). An agent that only reads files then knows that
  `src/plc` and `csv/` are older than CLICK's last save. The build writes the file under the workspace lock,
  and only if the workspace already has `src/plc`. It writes nothing after `invalidate()`, for example when
  Workspace setup pairs another workspace during the build. Into a paired workspace, it writes nothing if the
  folder has no `.clicknick.toml`.
  - The publish step marks the workspace as this build's (`on_project_generated`) right after the generation
    record, still under the lock. It then deletes the file. A build that fails after that leaves no file and
    keeps `project_is_current` True, because that code is from CLICK's last save.
  - A request that fails before `build()` runs writes the file through `mark_failed(workspace=, paired=)`,
    with the same guards. ConnectionSession passes the folder that the build would write
    (`ConnectionSession._build_target`): the paired workspace, or `pyrung_project` in CLICK's temporary
    folder. One case cannot know the folder: no SC_.mdb, no paired workspace, and no earlier lookup in the
    session that found CLICK's temporary folder. That failure writes no file. A `mark_failed` on the Tk
    thread skips the file when a backup or restore holds the workspace lock, so the main window never waits.
    A failure that waits for a running build (`mark_failed` while BUILDING) leaves the file to that build.
  - `failure_note_written` says whether the latest failure wrote the file. Only then does the Simulator say
    that the workspace holds the code of an earlier build. A paired folder that moved gets no file and no such
    text.
  - A mirror sync copies the file first, before `csv/` and `src/plc`. If the active workspace has none, the
    sync deletes the mirror's copy last. A sync that stops partway then never leaves a mirror whose code is
    older with no file. Backups, restores, Review Changes and the watch on `src/plc` never read it, because it
    is outside `src/plc`, `csv/` and `csv_output/`. **Export Workspace** and **Move or Rename...** take it with
    the rest of the folder.
- `SavedProgram.save_count` is the one signal that CLICK saved. Only the ScrWatcher raises it, once per save.
  The ScrWatcher checks the Scr*.tmp files every 3 s (`SCR_WATCH_INTERVAL_MS`). After it sees a change, it
  checks every 500 ms (`SCR_SETTLE_MS`). It counts a save once two checks in a row (`SCR_QUIET_CHECKS`) find
  the files unchanged. A Sync rebuild, Reload from CLICK, a workspace change, a retry and a failed build leave
  the count as it was.
- `AnalysisService.status` reads BUILDING until a build finishes that serves every request made so far.
  `mark_building` returns the count of requests, and `build(serves=)` takes it. Suppose a build of the files
  from before a save finishes while the save's build is queued. The status stays BUILDING. So no reader pairs
  a new save with the `csv/` of the save before. The readers are `saved_program()`, `rung apply`, the
  Workspace status and the simulation.
- Suppose a request fails before it is queued while a build runs. That is `mark_failed` without `serves`, as
  when there is no database or no Scr*.tmp file. The status stays BUILDING. The failure shows once the build
  that serves every request finishes, unless a later request replaced it.
- The generated code, the project that the build writes and the tag map all come from one nickname snapshot
  that the build reads from CLICK's database. The tag names are the ones that pyrung's own reader gives for
  that snapshot's `nicknames.csv` (`services/tag_names.py`). So they match the code, whatever pyrung does with
  spaces. ClickNick's edits reach the analysis on the next build after a Sync.
- `clicknick-cli` finds tags by the workspace's names (`project_tag_to_addr_key`).
- pyrung writes `nicknames.pyrung.csv` beside `nicknames.csv`. It is pyrung's export of the code as pyrung
  generated it. The workspace's `project_to_csv.py` compares the code with it, and writes `nicknames.csv` back
  with only the user's edits changed. A copy from another build would make every change since that build look
  like an edit. So every build replaces the file (`_GENERATED_FILE_NAMES`), and a sync to a mirror replaces the
  mirror's copy, or deletes it if the active workspace has none. If `nicknames.csv` is there and
  `nicknames.pyrung.csv` is not, `project_to_csv.py` exits with code 1.
- The build writes `src/plc/nicknames.pyrung.csv.sha256` (`EXPORT_STAMP_NAME`, `write_export_stamp`). It holds
  the SHA-256 of the `nicknames.pyrung.csv` that the build made. It is part of `src/plc`, so it goes with the
  code through every backup, restore, sync and copy, and the generation record counts it. Before `tag apply`
  and `rung apply` stage tags, they check the export against it (`export_matches_stamp`). If either file is
  missing, or they do not match, they stage nothing and say why (`NoTagBaselineError`). So no writer has to
  keep the two together step by step: a backup, restore or sync that stops part way ends in that refusal, not
  in wrong tags. An edit to tags.py does not touch the stamp.
- `csv/analog_inputs.json` records the analog inputs that a workspace was generated with. ClickNick does not
  read it.
- If pyclickplc raises `ValueError` while the build reads a malformed Project.ini, the build goes on with no
  analog inputs. pyclickplc skips a module that it does not know, and lists it in `read_modules(...).unknown`.
  The build then goes on with the analog inputs of the other modules. If the CPU is the unknown module,
  pyclickplc reads no option slot either, so the build has only the expansion modules' inputs. In both cases
  the build stores a warning in `AnalysisResult.warning` (`AnalysisService.build_warning`).
  `ConnectionSession.build_warning_to_report` hands it to the main window once, and `clicknick-cli check`
  prints it with `NOTE:` at the start of each line. `OSError` still fails the build.
- The build calls pyrung's importer twice, once for the code and once for the workspace's files. Each call
  runs inside `codec_warnings.recording_import()`. That block does not take the lock of `recording()`, so the
  Tk thread never waits for a build. The build keeps
  each UserWarning that its own thread issues, once by its text, and stores the list as one more entry of
  `AnalysisResult.warning`. A blank line separates two entries. laddercodec's warnings in the same call are
  passed on and stay out of the build warning, because `program_save` already reported those rungs. A warning
  from another thread never reaches the build warning.
- pyrung holds two markers in place of a CLICK rung. `undecoded()` stands in for a rung that laddercodec
  could not decode. `as_drawn()` holds the rows of a rung that CLICK's Syntax Check refuses, such as a bridge,
  and the build succeeds. pyrung leaves every rung after either marker out of the Program, in the same main
  program or subroutine. The build stores the CLICK rungs that the markers stand in for
  (`program_stops_in`, `AnalysisService.program_stops`) and pyrung's `undecoded_notice()`
  (`undecoded_notice`) beside the warning, not in it. The Paste Again box already tells the user once about
  the rungs that ClickNick could not read. Check Program and the Address Editor's filters that read the
  program name each stop with every result, because every such result stops at them. A stop at `as_drawn()`
  also gives CLICK's reason and error, such as C0001. `AnalysisService.run_validation()` returns the findings
  together with the rungs from the same result. If a build finishes during the check, the rungs still describe
  the program that was checked. `clicknick-cli check` checks `src/plc/main.py`, so it reads the markers from
  that file.
- `undecoded()` records CLICK's rung number. `as_drawn()` does not, and pyrung's rung number can differ from
  CLICK's, because pyrung splits a CLICK rung with several wires into several rungs and holds a For loop as one
  rung. `click_rung_number` finds the rung with the same rows in the workspace's `csv/`. If it finds none, the
  stop says "a rung of" its program.
- pyrung's generated files say nothing about ClickNick. Everything that an AI assistant needs to know about
  ClickNick is in `services/workspace_guide.py`. When ClickNick's commands, menus or workspace rules change,
  change that text too.
- The workspace build writes `AGENTS.clicknick.md` (for an AI assistant) and `README.clicknick.md` (for the
  engineer) at the workspace root, before it calls `ladder_to_pyrung_project` (`write_guides(staged_dir,
  workspace_kind)`). A build replaces both files (`_GENERATED_FILE_NAMES`). A sync to a mirror writes the
  persistent guides there with `write_guides(mirror, "persistent")`. It never copies the active workspace's
  guides, because those can be the temporary ones.
- The build passes `GUIDE_FILES` to pyrung as `host_guides`. pyrung links both guides from its own files.
  `AGENTS.pyrung.md` then leaves out how to start a session and how to get changes into CLICK, and
  `README.pyrung.md` leaves out its link on getting changes into CLICK. ClickNick's guides say both.
- The guides do not say how to start a session without **Simulate**, or how to export the program without
  `rung apply`.
- pyrung writes the workspace's `pyproject.toml` once, with `pyrung>=<version>`, and a build never replaces it.
  So each build sets every pyrung entry in the file's `[project] dependencies` to `pyrung==<version>`, where the
  version is that of the pyrung that ClickNick imports (`services/pyrung_pin.py`). The entry keeps its extras and
  its marker. The rest of the file stays byte for byte, a UTF-8 byte order mark included.
  - The build pins after it records the generation, inside the workspace lock. If the new source is not
    published, the pin stays as it was.
  - The build leaves the file alone if `[tool.uv.sources]` names pyrung, if no dependency names pyrung, or if the
    entry names pyrung by a URL.
  - It also leaves the file alone, with no warning, if the pyrung that ClickNick imports is not a release (a dev,
    pre or post version, or one with a local `+...` part), as with the sibling checkouts of `make install-dev`.
  - If the pin fails for any reason, the build goes on and the reason becomes a build warning.
  - A sync to a mirror pins the mirror's file too. If that pin fails, the sync says nothing, and the next build
    into the mirror tries again.
  - The pin reads only the workspace's own `pyproject.toml`. If the workspace is a member of a uv workspace whose
    root `pyproject.toml` names pyrung in `[tool.uv.sources]`, the build does not see that and pins anyway.
- pyrung's `.claude/settings.json` allows only `uv run pyrung live`. The build adds `Bash(clicknick-cli *)` to it
  (`allow_clicknick_cli`) before it publishes the folder. A workspace that already has the file keeps its own.
- The user owns `AGENTS.md`, `README.md` and `CLAUDE.md`. pyrung updates only the line in each that holds
  `<!-- pyrung:guidance -->`, and only in a file that is already in its output folder. So the build copies
  the workspace's three files into the staging folder first (`_stage_user_seeds`), and pyrung updates them
  there. ClickNick never edits that line itself. pyrung's rule decides every case: a file with no marked line
  stays as it is, an old one-line `CLAUDE.md` gets the new seed, and a file that is not UTF-8 stays as it is.
- The publish step writes a seed back only if the workspace's file still holds the bytes that were copied in
  (`_publish_user_seed`). If the user changed it during the build, the next build updates it.
- A file that an older pyrung wrote in full holds `<!-- pyrung:workspace-lifecycle:start -->` and no marked
  line. pyrung would leave its old guidance in place, so the build does not copy it in. The publish step
  renames it to `*.previous.md` and writes pyrung's new seed in its place.
- A mirror sync copies these three files only when the mirror has none. The next build into the mirror updates
  the marked line in the user's own copies.

## rung diff and rung verify

- `rung diff` exports `src/plc` to a temporary folder (`_export_to`). An open Review Changes window may read
  the workspace's `csv_output/` again, so `rung diff` must not change that folder. It shows `render_diff` and
  one reason for each difference (`difference_reasons`). It never calls `show_proposal` or `record_staged_rungs`. If `src/plc` is unmodified, it
  exports nothing.
- `rung apply` stores its export in `ConnectionSession.staged_export`, in memory only, because the build after a
  save deletes `csv_output/`. It does so last, after the comparison and Review Changes succeeded. An apply that
  fails, that finds `src/plc` unmodified, or that changes no rung and deletes none, leaves the earlier record.
  Otherwise the newest apply replaces it.
- `rung verify` fails while CLICK's files differ from the last save that the ScrWatcher counted
  (`has_unseen_change`). The workspace then still holds the save before. It also fails if CLICK's
  files cannot be listed or are gone.
- `rung diff` and `rung verify` read CLICK's program from `saved_program().csv_dir`, never from `project_dir`,
  which can hold an earlier save.
- `rung verify` never counts a staged rung that CLICK does not have. It may count too few. S is the number of
  rungs that were changed at apply, skipped and unselected ones included. D is the number of exported rungs, in
  the programs of S, that match no rung in CLICK now. The count is `max(0, S - D)`. Never use the positions that
  the rungs had at apply. `tests/test_rung_verify_oracle.py` checks the rule.
- A CLICK rung that ClickNick cannot read, or whose comment it could not read, matches nothing. If a record
  names no rung, or a rung that CLICK does not have, no rung of that program matches. If
  `legacy_encodings.json` or `unread_comments.json` is damaged, no rung of any program matches. An unread
  comment in a program that the apply did not change is only a note (`StagedExport.touched`).
- Anything missing, extra or unknown makes the command fail (`ValueError`, so exit code 1). A program that is
  only in CLICK is listed and changes neither the count nor the exit code.

## Export Stripped Project

`services/stripped_export.py` builds the copy from CLICK's Scr*.tmp files, SC_.mdb and Project.ini. It never reads the
workspace, so it runs while a build runs. It writes only stripped text, also in its temporary folder. Nothing in the
copy may hold a nickname, a comment, the PLC name, the project name or a subroutine name.
`tests/test_stripped_export.py` searches every path and file for them. An error message can
contain these names. Show it only to the user. Never print or log it.

The copy lacks each rung that may hold text that laddercodec cannot remove. `StrippedExport.details()` names every
missing rung once, with CLICK's program name and rung number, and says why the rung is missing. That text and the
message of an error have no length limit. Show them with `show_message` (`widgets/long_message.py`), which opens
a window that scrolls when the text is long.

## Backups of src/plc

- `backup/src/plc` is the newest backup of `src/plc`. ClickNick takes a backup before a build replaces edited
  source, on `clicknick-cli backup`, and when the user keeps a chosen workspace's edits. A build that keeps
  the edits takes no backup.
- Each new backup first moves the current one to `backup/older/<YYYYMMDDTHHMMSSZ>/src/plc`. The folder is
  named in UTC by the time that the backup was taken (`backup/backup-time.txt`). When that file cannot be
  written, the backup's files are dated to that time instead.
- If any kept backup already holds the tree, ClickNick makes no new backup, and that backup becomes the newest.
- ClickNick deletes the oldest backups so that 5 are kept in all (`KEPT_PLC_BACKUPS`). It renames each one out
  of the listing before it deletes it. It deletes a backup only after the whole backup or restore has
  succeeded. If the backup or restore fails, `src/plc` stays as it was and no backup is deleted. Nothing
  refuses a save or a backup because of this.
- `clicknick-cli restore` takes the newest backup, and `restore <time>` takes an older one. It copies the chosen
  backup aside. Then it backs up `src/plc` if that differs from both the last generation and the chosen
  backup, and it replaces `src/plc`. Its pruning keeps the restored backup, so six may be kept until the next
  backup.
- A build, backup or restore that succeeds leaves the edits that `src/plc` held as the newest backup. A
  restore leaves them in `src/plc`, as the backup that it restored. A tree that was once in a backup, or that
  was in `src/plc` with edits when a build, backup or restore began, can be deleted only after 5 newer backups
  are kept. `tests/test_backup_oracle.py` checks these rules.

## The workspace lock

Each workspace folder has one lock (`workspace_writing`). A build holds it from its backup of edits to the
generation record. `backup`, `restore` and choosing a workspace hold it throughout. Moving a workspace
(`move_workspace`) holds the lock of the old folder and of the new one throughout. So do the sidecar writes
in `workspace_mirror.py`: `make_home_workspace` when the user answers Yes to ClickNick's offer of a workspace in
the folder for all PLCs, and `record_project_file` when a session opens and when the user answers Yes to
sharing a workspace. If the lock is busy, `make_home_workspace` raises `WorkspaceBusyError`, makes nothing, and
the Workspace group shows the error. `record_project_file` writes nothing and returns None. At connect,
ClickNick then asks the user before this project uses the workspace (`pairing.unconfirmed`). If the sidecar
names another PLC by then, `record_project_file` raises WorkspaceTakenError, and the project keeps the
temporary workspace. `make_home_workspace` also creates the sidecar only if it does not exist (`create=True`),
because the lock does not reach another ClickNick. The build waits for the lock. The others run on the Tk
thread, so ClickNick refuses them (`WorkspaceBusyError`) and the window does not freeze. ClickNick refuses the
`clicknick-cli` commands that read the workspace the same way while the analysis is BUILDING (`_get_project_dir`).

A build never makes the folder of the paired workspace (`workspace_kind="persistent"`). The lock does not
reach File Explorer or another ClickNick, so the folder may move while the session pairs it. Before the build
and again under the lock, `check_workspace_exists` raises `WorkspaceMissingError` if the folder has no
`.clicknick.toml`. The build then writes nothing. The simulator settings (`save_state`,
`settle_state_file`) and a saved machine state (`save_machine_state`) never make the workspace folder either.
They raise the same error, and each caller reports it as a failed write.
