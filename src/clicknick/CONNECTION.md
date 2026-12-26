# The main window, the connection and CLICK's temp folder

Nothing loads this file automatically. The table in the root `AGENTS.md` says when to read it.

These notes cover `app.py`, `connection_controller.py`, `workspace_controller.py` and `connection_session.py`,
and CLICK's temp folder (`utils/click_temp.py`, `data/cdv_file.py`). They also cover the message boxes that
wait for each other (`utils/dialog_queue.py`).

## Rules

- Never call `ClickNickApp._refresh_ui()` by hand. See "Main window refresh".
- The Dataview Editor and Verify use only the connected window's DataView folder (`click_dataview_folder`).
  They never use another `CLICK (*` folder.

## Garbage collection

`ClickNickApp.run` creates a `TkGarbageCollector` (`utils/scheduling.py`). Python's garbage collector then runs
only on the Tk thread. Deleting a `tkinter.Variable` calls Tk, and on another thread that call waits for the Tk
thread. If the Tk thread was waiting for that thread, ClickNick hung. Do not call `gc.collect()` or `gc.enable()`
on another thread.

## Main window refresh

- `ClickNickApp._refresh_ui()` recomputes the window title, the project name and the Workspace details. It
  also sets the Test group's legend and its Start/Stop label. It enables or disables Tools > Redraw Ladder in CLICK >
  Now and the system nickname entry of the Repairs menu. It updates the label and state of each Open
  Workspace menu entry (`WorkspaceController.refresh_menu_states`). It shows the connected project's workspace
  in Workspace setup, if that window is open (`WorkspaceController.refresh_setup_window`).
- `_refresh_ui` also enables or disables the Review Changes button and the Workspace menu entry
  (`WorkspaceController.refresh_review_state`). They are disabled while the Workspace group's title says
  "Unavailable" or "Clean". `review_changes_state` lists the cases that keep them enabled on a clean
  workspace.
- The state must match src/plc as it is on disk whenever the user can see or click Review Changes. An editor
  outside ClickNick changes src/plc without telling ClickNick. Three things catch that:
  - The main window requests a refresh when it becomes the active window (`ClickNickApp._on_activate`).
  - The Workspace menu updates its entry as it opens (`WorkspaceController.refresh_review_now`).
  - While the main window is the active window, the connection watch compares the size and time of each file
    in src/plc with its last look every 2 seconds. It requests a refresh if one changed
    (`WorkspaceController.notice_source_change`). On a network share that does not answer, the look could hold
    up the window, so the watch does not look while another window is active. An error in the look does not
    stop the autocomplete popups.
- `ClickNickApp._on_store_changed` requests a refresh when the first edit that is not synced appears in the store,
  and when a Sync or a discard removes the last one.
- Assigning `_data` or `_session` (`_ShownState` attributes) schedules one refresh for when Tk is idle.
  Requests made before it runs merge into it.
- These also call `_request_ui_refresh()`: the `ConnectionSession` events (sync count, analysis progress,
  staged rungs), the simulation's status and Modbus events, and Workspace setup when it pairs another
  workspace.
- `_refresh_ui` also re-titles the open editor windows, and it skips a window that is being destroyed. The
  windows take the project name and analysis as getters, so they follow a project change.

## Message boxes that wait for each other

- On Windows, Tk runs `after` callbacks while a message box is open. If such a callback opens a box, the new
  box opens on top of the first.
- These boxes go through `ClickNickApp._dialogs` (`utils/dialog_queue.py`), so each one waits until the box
  before it closes:
  - **Paste Again** (`_report_legacy_encodings`). If you answer Yes, Review Changes opens after the boxes that
    wait.
  - **Check Program**, with the rule names that ClickNick removed from a saved check selection
    (`_report_dropped_checks`). If the window that asked for it has closed, the box opens over the main window.
  - **Workspace**, with the build's warning (`_report_build_warning`).
  - **Reload from CLICK**, when the reload fails (`WorkspaceController._reload_finished`).
  - **Redraw Ladder in CLICK**, the notice after the first redraw (`ConnectionController._show_redraw_notice`).
  - **Database Connection**, when ClickNick cannot read CLICK's database. ClickNick falls back to CSV after the
    user closes this box.
  - **Workspace**, when the CLICK window closes or shows another project and Workspace setup held a choice that
    was not applied.
  - **Workspace**, asking whether another project file with the same PLC name uses the paired workspace
    (`WorkspaceController.ask_to_share_workspace`). `_open_connection_session` queues it when Tk is idle. If
    the session has closed before the box opens, the box does not open.
  - **Workspace**, asking whether to add the PLC to the folder for all PLCs
    (`WorkspaceController.ask_to_add_workspace`). `_open_connection_session` queues it when Tk is idle, the same
    way. `_pair_after_choice` queues it when the user chooses where workspaces go. Yes may show an error box
    from inside it. The boxes that `place_after_build` opens after a build go through the queue too.
- The first three boxes work out their message when they open. If a newer build has replaced the build that
  asked for a box, the box shows what the newer build found. If the newer build has nothing new to say, the box
  does not open.
- If you add a box that can open when a build ends or after a Sync, show it through `_dialogs.show`.
- A box that does not go through `_dialogs` can still open on top of these. Four boxes open directly:
  - The two **Project Changed** boxes in `ConnectionController`. The code after each one must wait until the
    user closes it.
  - The **Unsaved Changes** question about Data View edits when the window closes
    (`DataSession.offer_to_save_dataview`). The data closes after the user answers it. If the user loaded other
    data while the question was open, that data stays.
  - The **Unsaved Changes** reminder that `clicknick-cli` asks for (`LiveServer._show_save_prompt`). The live
    server shows one reminder at a time by itself.
- The Simulator offers to write a changed program in a banner in its own window. That offer is not a box.

## Connection and lifecycle

- `ConnectionController` (`ClickNickApp._connection`) lists the CLICK windows, connects, follows a project change
  and runs the watch tick. It writes the session and the data only through the app (`_session`, `_open_data`,
  `_close_data`).
- `WorkspaceController` (`ClickNickApp._workspace`) runs the Workspace group, its menu entries and Workspace
  setup. It reads the session through the app each time.
- Connecting opens a `ConnectionSession` before CLICK's database loads. A project change replaces the session.
- `ConnectionController.close_session` is the one teardown. It drops the database load in flight, and it ends
  the watch, the popup, the Workspace setup window, the Simulator window, the simulation, the ScrWatcher and the
  analysis.
- Until ClickNick has read the database, the session builds nothing. `has_database` is False while the database
  loads and after the CSV fallback. In that time, the Workspace's **Review Changes**, **Reload from CLICK**, the
  simulation and applying Workspace setup refuse to run (`_project_session`). **Compare with > Folder** works
  without it.
- `no_database_reason` in `connection_session.py` says why a command cannot run. It tells the user to connect
  only when no window is connected. Otherwise it says that ClickNick is still reading the database
  (`reading_database`), that database access is off (`CLICKNICK_DB_BACKEND=none`), or to select the window
  again to load the database. In the last two cases, a command that needs only nicknames (`nicknames_needed`)
  also offers File > Load Nicknames from CSV. The status line (`_report_no_project_session`) and the commands
  that need the nicknames (`_report_no_data`) use it.
- `no_workspace_reason` says why a command that needs the workspace cannot run. Without the database, it
  returns the text of `no_database_reason`. Otherwise it says that the build failed, is running, or has not
  started. The app's commands use it.
- `clicknick-cli` gives the same reasons as the app, except while a build runs. Then it raises
  `WorkspaceBusyError`, the error that the workspace lock also raises. The live server reads the session through
  a getter (`get_session` on `DispatchContext`). A command that needs the addresses uses `no_database_reason`. A
  command that needs the workspace reports a failed build itself. It also reports a workspace folder that is gone
  after a finished build, and tells the user to use Workspace > Reload from CLICK. The app does not check for
  that folder. In every other case without a workspace, the command uses `no_workspace_reason`.
- ClickNick drops a database load if its session closed, or if a CSV load or another connect cancelled it. It
  does this also when that happens during the prompt to save the data that the load replaces.
- While a CLICK window is connected, its session's watch (`_monitor_task`) checks every 100 ms whether the window
  closed or shows another project. The watch shows autocomplete popups while `monitoring` is on and data is
  loaded. The new project's session starts watching even when following the project fails part way.
- On Windows, Tk runs the watch while a message box is open. While `DataSession.close` asks whether to save
  (`confirming_close`), the watch handles no window close and no project change, and it shows no popup.
  Handling one would close the data that the question is about. The first tick after the question handles the
  change, because the window stays closed and the title still names the new project. During the question, the
  watch still records a title that names no project (`project_unloaded`), because CLICK shows that title only
  for a moment. `_open_data` (a CSV or database load), `connect_to_instance` and `on_closing` reach this
  question. The refresh of the window list (`refresh_click_instances`) waits the same way. `confirming_close`
  counts the open questions, because a second `close()` can start during the first one, such as when the user
  picks a window in the list.
- If the watch or the refresh sees the window close during the question, it records the window's temp folder
  on the data (`DataSession.click_window_closed`). Then the Data View Editor saves no Data View into that folder.
  Yes to the question about address edits on database data saves nothing, because the database belongs to the
  closed project. A message tells the user.
- The watch counts the window as closed only when `check_window_exists` finds no visible window of CLICK's
  process. If the window lookup raises, `check_window_exists` prints the error and returns True. The watch,
  `refresh_click_instances` and the CSV load then keep the session and the data, and the watch checks again
  100 ms later. pywin32's EnumWindows raises if a callback returns False while the thread's last error is set.
  So every window lookup in `utils/win32_utils.py` returns True from its callback and lists every window.
- When the session opens, it pairs the durable workspace for the project's PLC name and project file
  (`pair_workspace`). ClickNick never makes a workspace by itself. If the user chose one folder for all PLCs
  (`AppSettings.workspace_home`) and the PLC has no workspace, the pairing offers the PLC's folder there
  (`pairing.offer`). If the project has no PLC name, `pair_workspace` reads nothing, and the pairing holds
  only the folder for all PLCs (`pairing.offer_home`). If Project.ini cannot be read, the pairing offers
  nothing, and its error says why (`ConnectionSession.workspace_pairing`). `_open_connection_session` then
  asks once whether to make the workspace (`WorkspaceController.ask_to_add_workspace`). Each connection asks
  again. A connect again to the same window and project is a new connection. The build starts at once, into
  the temporary workspace. A pairing that waits for the share question (`pairing.unconfirmed`) starts no
  build. A command that needs the workspace then says why (`no_workspace_reason`).
- Yes to the offer makes the workspace (`_add_workspace`). `make_home_workspace` checks the folder again, then
  creates the sidecar only if it does not exist (`create=True`). The temporary workspace is then copied into
  the folder, and the project uses it. While a build writes the temporary workspace, or after a build of an
  earlier save failed, the copy cannot run. The session then keeps the offer (`workspace_after_build`), and
  `WorkspaceController.place_after_build` makes the workspace after a build that succeeds. `_on_build_finished`
  posts it to the Tk thread through the app's inbox (`ClickNickApp._ui`). If the user answers No, ClickNick writes nothing and does not
  keep the answer, so the next connection asks again. If the session closes, or the project changes, before
  the user answers, the answer is dropped.
- With `offer_home`, one window asks for the PLC name and the Yes or No (`views/add_plc_dialog.py`,
  `WorkspaceController._name_and_add`). The window says why and stays open in these cases:
  - The name fails `validate_click_name`.
  - Windows keeps the name for a device, such as `CON`.
  - Project.ini cannot be read when the user answers Yes.
  - Project.ini holds a name by then. ClickNick never writes over it.
- Yes writes the name to Project.ini, as `_ensure_plc_name` does, and pairs the project again with the name.
  If the PLC has a workspace by that name, the project uses it. Otherwise Yes makes the workspace that the new
  pairing offers, with no second question. If the PLC's workspace was made for another project file, the share
  question follows (`ask_to_share_workspace`). That question asks about another project file, so it is not a
  second add question.
- When the user chooses where workspaces go in Workspace setup (`choose_home`, `change_home_folder`),
  ClickNick saves the answer and pairs the project again (`_pair_after_choice`). If the new pairing offers a
  workspace, ClickNick asks the same question at once, even if the connect asked it already. The first
  question when Workspace setup opens does the same. If `_pair_again` makes no new pairing, ClickNick asks
  nothing. After a Yes that waits for a build (`workspace_after_build`), it asks nothing either, and the
  workspace is still made in the folder that the user said Yes to.
- Once **Find Existing...** has read a workspace for the PLC, the session records it (`found_workspace`), even
  if the user declines it. For the rest of the connection, ClickNick offers to make no workspace for the PLC
  (`WorkspaceController._adds_nothing`). It asks no add question, and Workspace setup shows no add button. The
  user has just seen a workspace for this PLC, so an offer to make a second one would surprise them. The
  pairing is frozen and does not change. **Choose Folder...** can still make a workspace.
- `project-sidecars.json` records the known workspaces in three places: the list of sidecars, the preferred
  workspace for each PLC name, and the PLC name of each sidecar (`plc_names`). A workspace whose sidecar is
  missing may be on a drive that is not connected. Only a choice that the user applies in Workspace setup
  (`_apply_setup`, after **Choose Folder...**, **Find Existing...** or the list of known workspaces) drops such
  a workspace from the list. Every other write keeps it (`remember_project_sidecar(forget_missing=False)`): the
  pairing, and Yes to the offer. An older ClickNick may also drop it from the list and keep the preferred
  workspace.
- `_survey` reads every record of a workspace for the PLC. It reads the locator once. Then it reads each
  sidecar that one of the three places names and, with one folder for all PLCs, the sidecar in the PLC's
  folder there. If a sidecar in the list reads and the locator records no PLC name for it, as in a locator that
  0.30.0 wrote, `_survey` records the name (`remember_project_sidecar(forget_missing=False)`). That is its only
  write. Pairing and offering use the result by two rules:
  - **Pairing.** A sidecar that cannot be read, or that names another PLC, is skipped. If a readable workspace
    for the PLC is found, it is paired, whatever else cannot be read. A sidecar for the PLC that the list
    leaves out is added back to the list.
  - **Offering.** ClickNick offers a workspace only when it can tell that the PLC has none. The locator and
    `workspace_home` in the settings file must read, and the PLC's folder must be new or empty and listable.
    Every sidecar that may hold the PLC's workspace must be reachable. A sidecar may hold it unless the
    locator records it as another PLC's: in `plc_names`, or as another PLC's preferred workspace. So a damaged
    or missing sidecar of another PLC stops no offer. A missing sidecar in the PLC's folder stops nothing,
    because that is where the workspace would go. Otherwise the pairing's error names the file or the folder,
    and nothing is offered.
- ClickNick reads each of these files as present, missing or unreadable (`services/unreadable_file.py`). Only
  FileNotFoundError counts as missing. A file that another program holds open, or that is empty or damaged,
  raises `UnreadableFileError`. ClickNick never takes such a file as missing, because it may record a
  workspace. Its error names the file (`unreadable_message`). For a sidecar that it cannot reach, the error
  says whether the drive or network share is not connected and names it, whether the folder does not exist,
  or whether the folder holds no sidecar (`unreachable_message`). If only the settings file cannot be read,
  the PLC's known workspace is still paired. Opening Workspace setup pairs the project again (`_pair_again`).
  If that pairing offers a workspace, the window shows the add button, which does what Yes does
  (`_add_from_setup`). Opening the window does not ask the question again.
- `remember_project_sidecar` never writes over a locator that it cannot read. `_apply_setup` checks the locator
  before it writes a sidecar (`check_locator_readable`), so Workspace setup then writes nothing either. The
  locator and each sidecar reach the disk (`os.fsync`) before they replace the old file.
- The Workspace setup window and its unapplied choice (`pending_workspace`) belong to the session. They close
  with it, when CLICK's window closes or shows another project. `ConnectionController.close_session` returns True when
  the Workspace setup window held a choice that differs from the pairing (`has_unapplied_choice`).
  `_handle_window_closed` and `_handle_project_change` then show a warning that the choice was not applied.
  They show a dialog, not a status message, because the load rewrites the status line.
  Closing the Workspace setup window by hand drops the choice without a notice.
- The window (`views/workspace_setup_window.py`) only shows what `WorkspaceController._setup_view_state`
  returns and calls the controller's methods. It has three groups:
  - **This PLC** shows the PLC name and the workspace. While there is one, it shows **Open Folder**,
    **Move or Rename...** and **Use Another Workspace...**.
  - **Set up this PLC** shows only while the project has no workspace. It holds the add button, the list of
    known workspaces with **Find Existing...**, and **Choose Folder...**.
  - **Where new workspaces go** is the only place to change that answer after the first question.

  Each button runs through `ClickNickApp._dialogs`, so a box that a build opens waits until its dialogs close.
- **Choose Folder...**, **Find Existing...** and a pick in the list ask at once whether to apply the folder
  (`_offer_to_apply`). Yes runs `_apply_setup`. After the question, the choice is dropped, whether or not it
  was applied. The choice never changes the pairing. `WorkspacePairing` is frozen, so only a new pairing can
  change what the project uses. **Choose Folder...** refuses a folder that holds files and no
  `.clicknick.toml`, and an empty folder inside a workspace (`enclosing_workspace`). A build of that
  workspace could delete it. If the folder holds a workspace of the same PLC, `_offer_to_apply` asks nothing,
  and `_apply_setup` asks its question about the files that it will replace. If the folder is the paired
  workspace, `_offer_to_apply` asks nothing and applies nothing.
- **Use Another Workspace...** opens a menu with the PLC's other known workspaces and **Find Existing...**.
  It offers only workspaces that exist. To put the workspace in another folder, the user moves it with
  **Move or Rename...**. A pick goes to `_apply_setup` with no question first (`_switches`). `_apply_setup`
  refuses a folder that has no `.clicknick.toml` by then. It asks one question, which names the workspace
  that the project will use and says that the current one stays where it is. On Yes it records the project
  file in the chosen workspace's sidecar and pairs that workspace as it is. It copies nothing into it
  (no `sync_workspace_to_mirror`), and the next build writes its generated files. The workspace that the
  project leaves stays in the locator.
- **Move or Rename...** (`WorkspaceController._move_or_rename`) asks for the folder to move into and the
  new name (`views/move_workspace_dialog.py`). It starts with the folder that holds the workspace and the
  PLC's folder name (`workspace_folder_name`). `move_workspace` in `services/workspace_mirror.py` does the
  move:
  - It refuses a new folder that holds files, that is inside the workspace or holds it, or whose name Windows
    does not allow. It refuses a new folder inside another workspace (`enclosing_workspace`), because a build
    of that workspace could delete it. It also refuses while it cannot read the locator. Nothing changes
    then.
  - It holds the lock of both folders throughout (`workspace_writing`).
  - On one drive, it renames the folder. If the new folder appeared in the meantime (`FileExistsError`), the
    message says that it holds files. If the rename fails for another reason, a program may have a file in
    the folder open, and the message says so.
  - Across drives, it first renames the folder and back, to learn whether a program has a file in it open.
    It copies the folder to a hidden folder beside the new one, and checks that the copy lists the same
    files with the same sizes. Only then does it rename the copy to the new folder. If that fails, it
    deletes the copy and makes the empty new folder again if it removed one.
  - Then it writes the locator. The new sidecar takes the old one's place in the list, as the preferred
    workspace and in `plc_names`. Nothing else in the locator changes. If the write fails, the folder goes
    back, or the copy is deleted, and the message says where the workspace is.
  - On one drive, if the folder cannot go back either, `move_workspace` raises `WorkspaceLostError`. The
    folder is at the new place, and the locator still names the old one. The controller drops the pairing
    (`ConnectionSession.workspace_moved` with an error), so builds go to the temporary workspace and
    **Set up this PLC** shows. It lists the folder at its new place, and the message tells the user to pick
    it with **Find Existing...**.
  - Across drives, it deletes the old folder last, its `.clicknick.toml` first (`_delete_workspace`). If
    the delete fails, the workspace has moved, and a warning tells the user to delete the old folder. If
    the `.clicknick.toml` is left, the warning says that ClickNick treats the old folder as a workspace
    until that file is deleted.
- The controller refuses the move while the simulation is on, while the Simulator window is open, while a
  build runs (`ConnectionSession.build_running`) and while Review Changes shows the workspace's files
  (`ClickNickApp._workspace_review_open`). The move runs on the Tk thread, inside the dialog, so no build
  can start during it. If it fails, the dialog shows why and stays open. If the project uses another
  workspace by the time the user clicks Move, the dialog says that nothing moved. After a move, the project
  uses the workspace at its new folder with no build (`ConnectionSession.workspace_moved`). The analysis
  keeps its result and points at the new folder (`AnalysisService.relocate`), and so do the simulator
  settings.
- A build never makes the folder of the paired workspace. If the folder is not there, or has no
  `.clicknick.toml`, the build fails with `WorkspaceMissingError` and writes nothing. It checks before it
  starts and again under the workspace lock, before it copies the project in. The user may have moved the
  folder in File Explorer, or another ClickNick may have moved it. The message names the folder and tells
  the user to pick it with **Use Another Workspace... > Find Existing...**. The Workspace group and
  `no_workspace_reason` show the message without the class name (`build_error_text`). The simulator
  settings and the saved machine states never make the folder either (`check_workspace_exists`).
- The first time the user opens Workspace setup, `WorkspaceController` asks where to create workspaces
  (`views/workspace_home_dialog.py`). `_apply_setup` asks the same question if it has no answer when it creates
  a workspace. The question opens directly, because the user's click opens it. If the user closes it, ClickNick
  saves no answer and asks again next time. If the settings file cannot be read, ClickNick does not ask,
  because saving the answer would replace that file. The window then disables **Where new workspaces go** and
  says why.
- `monitoring` is the user's choice. It starts on. **Stop** turns it off, and only **Start** or a window that the
  user picks turns it on again. A project change, the CSV fallback and an automatic connect leave it as it was.
- When the window closes, database data closes, and CSV data stays loaded. The app reads the CSV path
  (`_csv_path`) from the loaded CSV store. Unsaved address edits on database data go without a prompt. If the
  Data View Editor has unsaved edits, ClickNick first asks whether to save them. The question has Yes and No,
  and no Cancel, because the data closes either way. Before it asks, ClickNick cancels each cell editor whose
  text will not commit (`drop_open_cell_editors`). That text counts as an edit, and a message after the save
  names each such cell. Yes saves every Data View that it can. If the user cancels a save or a save fails, the
  question comes back.
- CLICK deletes the window's temp folder when the window closes, and a file saved there never reaches the
  project. `_handle_window_closed` records the folder on the data, for CSV data too
  (`DataSession.closed_click_folder`). Every save in the Data View Editor reads it from the data: Save, Save All,
  Export and the close prompts. A Data View whose file is in that folder is saved only into a folder that the
  user picks outside it, even while the temp folder still exists. Save As and Export refuse that folder.
- Refreshing the window list connects to the first window only when nothing is connected and no data is loaded.
  Otherwise the user picks. The list skips titles without a project. So ClickNick closes a connected window that
  is missing from the list only when its process is gone.
- The combobox always lists and selects the connected window, under the project that it shows
  (`_show_instances`).
- Closing ClickNick goes through `_close_data(prompt_save=True)`. Cancel or a failed save keeps ClickNick open.
- `_close_data` and `_open_data` run the save prompts inside `ConnectionController.redraws_held`. Yes can save
  the Data View Editor's files and then Sync. The one redraw for both starts after both writes, while the
  window is still connected. A redraw that waits for another one would not run after ClickNick closes or
  connects to another window.

### Another project in the same window

The watch sees another project when the title names another file. It also sees one when the title names a
project after a title that named none, even if the file name is the same (`project_unloaded`). CLICK's title
names no project while File > New or File > Open replaces the project. File > New in an unsaved
`NewProject1.ckp` makes another `NewProject1.ckp`. In CLICK 4.00, the title was seen to name no project for
about 0.2 s during File > Open. During File > New, it names none until you finish the Startup dialog. The watch
reads the title every 100 ms. If the Tk thread is busy, it can miss a title that names no project for so short a
time. A File > Open of a project with the same file name then goes unnoticed.

When the window shows another project, CSV data stays loaded. A Save As keeps the window's `CLICK (hwnd)`
folder, database and DataView folder, and so does opening another project. From the file name alone, ClickNick
cannot tell the two apart.
So it asks whether to keep the unsaved address and Dataview edits on database data for the new project
(`_keeps_edits_for`). Text in a cell that will not commit counts as an edit. The question tells you to choose
Yes after a Save As. It leaves that advice out when the title named no project first, because Save As never
shows such a title.

- If you keep them, the data and its windows stay open, the store's file monitor reads the new database, and
  Sync and the Dataview Save write there.
- If you do not, the database data closes with nothing saved, and the new database loads. A save after
  File > Open would overwrite the other project's .cdv files.
- Over CSV data, the question covers only Dataview edits, including text in a Dataview cell.
- A Dataview Editor that stays open lists its folder again when the edits were kept. Otherwise ClickNick closes
  it without saving and opens it again on the window's DataView folder (`_reopen_dataview_editor`).

## CLICK's temp folder

CLICK keeps each open project in a `CLICK ({hwnd:08X})` folder, one per window. The hwnd is the handle of
CLICK's window. ClickNick looks for that folder under the Windows temp folder (GetTempPathW), in its long form.
The root `AGENTS.md` has the rule that every lookup goes through `utils/click_temp.py`.

The Dataview model takes the folder as a getter (`_dataview_folder`). With no window connected, the getter
returns the loaded CSV's folder, or none.

When the user saves in CLICK, CLICK packs into the project the .cdv files in the DataView folder that the
project already has. CLICK was observed to ignore a new .cdv there. A file that ClickNick writes there does
not make CLICK count the project as changed. CLICK then closes without asking to save. So after the Data
View Editor saves a file into the connected window's DataView folder, ClickNick runs the nickname redraw
(`ConnectionController.after_dataview_save`). CLICK then counts the project as changed. The section on Sync in
`src/clicknick/data/AGENTS.md` says when the redraw runs. `utils/click_temp.py` compares the paths
(`path_in_folder`). Windows paths ignore case.

If CLICK has one of those Data Views open, a File > Save in CLICK was observed to write CLICK's own copy over
ClickNick's file. So after the save, ClickNick warns the user to close that Data View in CLICK first.
`detection/dataview_windows.py` lists the CLICK process's Data View windows. CLICK 4.00 was observed to give
each one the class `TfrmDataView` and the title `Data View -[<file stem>]`.
