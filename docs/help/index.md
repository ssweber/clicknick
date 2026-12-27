# ClickNick help

The product tour explains why the tools are useful. This page is the starting point for using them.

## Start here

- [Install ClickNick](../install.md)
- [Connect a project and try the core workflow](../getting-started.md)
- [Take the six-part product tour](../tour/simulator.md)
- [Editing tools](../editing.md) — Address Editor, Tag Browser, Data View builder

## Check Program

Click **Check Program**. It reports findings with the rung source, a severity, and a fix hint where there is one. It reads the saved ladder files, not unsaved edits, so save in CLICK first.

### Check preferences

**Choose Checks** sets which checks run. With a workspace, ClickNick saves them in `[tool.pyrung.check]` in the workspace's `pyproject.toml`, and keeps them when it builds the workspace again. Without one, they are your defaults for every project. The window shows where it saves.

```toml
[tool.pyrung.check]
extend-select = ["CMP"]
ignore = ["CMP_STATIC_ON_LEFT"]
```

`extend-select` adds checks to pyrung's core checks, `ignore` removes them, and `select` replaces them. `clicknick-cli check` uses the same settings. `clicknick-cli check --list` lists every check with its title and marks the ones that run.

## Simulator

Run the saved program without the PLC, and keep it current as you edit.

1. Save in CLICK, then click **Simulate**. The Simulator draws your hardware from System Configuration. It reads the saved ladder files, not unsaved edits.
2. Flip the CPU to **RUN** and work the switches, or step one scan at a time.
3. Right-click a point to ask about it: **Why is it ON?** (or OFF) on any input or output, and on outputs **Show simplified logic** and **How (experimental)** to turn it on or off. For any other address, such as a C bit or a timer, click **Why...** on the toolbar and type its nickname or address. **Why** draws the rungs that write that address, with what passed power in green and what did not in red. Double-click a contact there to trace it further, and **Back** returns. The button below the rungs shows the other rungs that lead to them. If an earlier scan set the value, such as for a latched bit, **Show scan** draws the rungs as they were then. The other questions run in the Console, so you see the command they used.
4. Force a point from the same right-click menu (**Force ON** / **Force OFF**, or **Force value...** on an analog channel; **Release force** undoes it), or double-click an output to force it the other way from what it shows.
5. Change the ladder and save in CLICK. The simulation keeps running the program it has, as a PLC does until you load a new one. The Simulator offers you the new program. Choose how to load it:
    - In RUN, **RUN Time Edit** loads the program and keeps every value, timer and force. **Stop and Write** goes through STOP and back to RUN. It keeps retentive values and forces and clears the rest.
    - In STOP or while stepping, **Write** loads the program and keeps the values and the mode.

A force on a point that no rung uses waits, with a dashed padlock, until a program with such a rung is loaded. SC and SD take no force. To set a writable one for a scan, type `patch SD31 7` in the Console.

When you edit the workspace's ladder source (`src/plc/`), the Simulator offers the new program the same way. In the Console, `reload` loads it too.

- **Restart** on the Simulator's toolbar starts over from what the workspace holds now (CLICK's last save and any edits). It starts from power-on values or your [PLC data file](#plc-data-file), in the same mode, and keeps your switches, forces and bench links.
- If your program uses the PLC's date and time, the toolbar shows them. Click them to set another date and time, such as 17:59:50 to check a rung that turns on at 18:00. In STOP the clock stands still. A **Restart** sets it back to the computer's time, or to the date and time in your [PLC data file](#plc-data-file) if it has them.
- The simulation keeps running after you close the Simulator, so the Data View Editor or an HMI can stay connected. To stop it, click **Stop** beside the Test heading in the main window. That heading also shows whether the simulation is running (**Test - Sim on :502**).

Each thing you do on the panel appears in the Console as a green `#` line with the matching command, such as `# force Motor_Run false`. This teaches you the Console's commands as you use the panel.

### The Console

The Console is the pane at the bottom of the Simulator. <kbd>Ctrl</kbd>+<kbd>`</kbd> shows or hides it, and **Pop out** gives it its own window. It takes pyrung's Console commands: type `help` for the list, or see [Console commands](https://pyrung.com/pyrung/guides/console/).

Two to start with:

```text
why Motor_Run
how Motor_Run
```

When the motor is off, `why Motor_Run` tells you what is holding it off. It shows the rung that drives the motor and the contacts that are not made. `how Motor_Run` searches for inputs you can set to turn the motor on. It answers with steps, such as "Set Start_PB=True", and shows what changed after each one. `how` can take a few minutes. On real programs it sometimes stops without an answer.

### Record a test

1. Click **Record**. A replay starts from the switches, values, forces and bench links that the Simulator has now.
2. Do what you want to test on the panel and in the Console.
3. Click **Stop recording**. ClickNick saves the recording in the workspace's `tests` folder, as `recording.rec` or the next free name, such as `recording-2.rec`. If the simulation stops first, for example when you click **Restart**, ClickNick saves the recording the same way.

Recording needs a workspace that you set up. On the temporary workspace, **Record** opens Workspace setup.

`uv run pytest` in the workspace replays each recording in `tests`. To check values, add lines such as `assert Motor_Run == true` to the end of the file. In the Console, `record <name>` starts a recording, and `record save <file>` stops it and saves it. See [Recordings as tests](https://pyrung.com/pyrung/guides/testing/#recordings-as-tests).

### Bench links

On the real machine, an output often comes back as an input. A valve coil drives a cylinder, and the cylinder's limit switch turns on a moment later. A bench link makes an output drive an input in the Simulator, with a delay, so you do not have to flip the switch by hand. A bench link is not in your CLICK project. It stays in the Simulator's settings between runs.

To make one, drag from an output's label to an input, or from an input to an output. You can also right-click the input and choose **Link to the tag that drives it...**. The input then shows a chip with its driver in place of a switch, and the chip counts down while the delay runs. The **Wiring** menu lists the links. You can turn them off or discard them there. A link waits, with a grey dashed ring on the input, while no rung uses the input or its driver. A cut waits while no rung uses its input.

A link that a tag's comment declares has a blue chip, and a bench link has a purple one. Right-click an input to change a declared link on the bench, or to cut it and simulate a failed sensor. **Save link to project** writes a bench link into the input's comment. Sync to keep it.

### PLC data file

The simulation starts from power-on defaults. To start from the controller's live values instead, save a data file in CLICK with **PLC > Read Data from PLC... > All > Save**, then choose **PLC Data... > Browse...** in the Simulator and pick the file. The Simulator also sets the switches and analog values from that file. The file is not the nickname CSV. Whenever the file changes while the simulation runs, the simulation starts over from what the workspace holds now.

If you picked a workspace folder and the file is outside it, ClickNick asks what the file holds before it loads it. Choose **Bug**, **Startup** or **Recipe**, give it a name and write a note. **Save** copies the file into the workspace's `tests/data/` folder with the note beside it, and the Simulator loads the copy. For a bug, **Save and copy prompt** also copies a prompt for your AI assistant to the clipboard. The prompt names the note and asks the assistant to reproduce the bug in a failing test before it changes the program. To load the file without saving it, click **Load without saving** or press <kbd>Esc</kbd>.

The **PLC Data...** menu lists the files saved in `tests/data/` under **Bug**, **Startup** and **Recipe**, newest first. Choose one to start from it again. A CSV file in `tests/data/` without a note shows under **Other**. To copy the prompt for a saved bug again, choose **Copy prompt for AI** and the bug. Without a workspace folder, the menu has only **Browse...**.

If you picked a workspace folder, the Simulator starts from the data file that you loaded last, even after you restart ClickNick.

If the Simulator says it could not load some Text addresses, a comma in a Text value is the cause. Replace the comma in CLICK and save the file again.

## Workspaces

### Workspace files

A workspace is a folder that ClickNick links to your open project. Until you pick one, ClickNick uses a temporary folder. To keep the work with the machine, open **Workspace > View/Setup Workspace...**, or **Options > View/Setup Workspace...** in the Workspace group. A small `.clicknick.toml` in the workspace holds the CLICK PLC name and the project file name, so ClickNick reconnects the same folder when you open that project again.

Workspace setup shows the PLC name and the workspace folder that the project uses. While the PLC has no workspace, **Set up this PLC** offers the ways to make one or pick one.

While the PLC has a workspace, **Move or Rename...** moves the workspace folder somewhere else or gives it a new name. The new folder must be new or empty, and must not be inside another workspace. ClickNick moves the whole folder, `.git` included, and the project keeps the workspace.

**Use Another Workspace...** switches the project to another workspace of the same PLC: one of its other known workspaces, or one that you find with **Find Existing...**. ClickNick asks first. It copies nothing into the workspace that you pick, and the workspace that you leave stays as it is. The next build replaces the files that ClickNick generates in the workspace that you picked.

If you move or rename the folder of the open project's workspace in File Explorer, the next build stops and names the folder. Pick the folder at its new place with **Use Another Workspace... > Find Existing...**.

The first time you open Workspace setup, ClickNick asks where to create workspaces. To change the answer later, use **Where new workspaces go** in Workspace setup. The answer applies to new workspaces only.

- **One folder for all my PLCs.** When you choose this, and each time you open a project whose PLC has no workspace, ClickNick asks whether to add the PLC to that folder. If you choose **Yes**, ClickNick makes the workspace in a folder named for the PLC, such as `Documents\ClickNick\Case-Packer`, and copies the temporary workspace into it. Each space in the PLC name becomes `-`. If you choose **No**, the project keeps the temporary workspace. The button in Workspace setup that is named for your folder, such as **Add to ClickNick folder**, does what **Yes** does. If the project has no PLC name, the question also asks for one, and **Yes** writes it to the project. Save the project in CLICK to keep the name. If ClickNick cannot use the folder for that name, it says why after you choose **Yes**.

  ClickNick does not ask while one of these is true. The Workspace group says which.

  - The PLC has a name, and the folder named for it holds files that are not this PLC's workspace.
  - The PLC has a name that Windows keeps for a device, such as `CON`.
  - A workspace that may be this PLC's is on a drive that is not connected.
  - ClickNick cannot read a file that may record this PLC's workspace.
- **Let me choose a folder for each PLC.** In Workspace setup, click **Choose Folder...** and pick an empty folder that is not inside another workspace, or make a new one. That folder is the workspace.

If you open another project file with the same PLC name, ClickNick asks whether it uses the same workspace. If you choose No, that project uses a temporary workspace until you pick a folder for it in Workspace setup.

On every CLICK save, and each time ClickNick connects to the project, ClickNick refreshes `src/plc/` (your ladder as Python), `csv/` (the CLICK snapshot it was built from), nickname data, and its generation scripts. Files you add are left alone. If you edited `src/plc/` and CLICK's program and nicknames have not changed since the last build, ClickNick keeps your edits.

### Backups and Reload from CLICK

If you edited `src/plc/` and a build is about to replace it, ClickNick copies it to `backup/src/plc/` first. It keeps the last 5 backups.

- **Restore Edits from Backup...**, in the Workspace's **Options** menu, puts back the newest backup. `clicknick-cli restore list` and `clicknick-cli restore <time>` reach the older ones.
- **Reload from CLICK** throws the workspace's edits away and restores the saved CLICK version. It takes the same backup first.

## Review Changes

Edits to the ladder text go back into CLICK through **Review Changes**. It draws CLICK's rungs and yours as CLICK draws them, and walks you through each paste in CLICK's ladder editor.

While the Workspace group says **Clean** or **Unavailable**, **Review Changes** is greyed out. On **Clean**, it stays available while you have edits that are not synced to CLICK yet. It also stays available while the backup of your edits holds rungs that CLICK does not have, and a click then offers to restore that backup.

- **The list** on the left shows each file as a card, with a grey line such as **15 rungs · 4 changed**. Click a card, or use the arrow keys, to choose a file. Drag the divider beside the list to make it wider or narrower.
- **The bold line** at the top says what to do in CLICK at the current step. It starts with the mark of the <kbd>Ctrl</kbd>+<kbd>C</kbd> check.
- **A strip on CLICK's ladder**, in the row of column letters, shows each step, such as `2/3 · Main Program · Select [4]–[6] · [Ctrl+V]`. Its **Next ▸** button does what **Next** does, so you can do a whole step in CLICK. On a step that pastes, **Load rungs** puts the new rungs on the clipboard again.
- **The panes** sit under the bold line, side by side. **In CLICK now** on the left shows CLICK's rungs, with CLICK's nicknames. **After the paste** on the right shows the rungs that replace them, with the nicknames that you have after the paste. Each rung has the number that CLICK shows at that step.
- **The toolbar** at the bottom holds **◀ Difference 1 of 3 ▶**, **Copy Diff** and the step's buttons. The blue button, at the bottom right, does the step.
- **The full card** opens above the toolbar when you click **Steps ▴** or press <kbd>F1</kbd>. It says what to do as numbered lines.

In the panes:

- Each rung sits across from the same rung on the other side. A grey gap sits across from a rung that only one side has.
- In a changed rung, the contacts, instructions and comment that differ have a darker background: red on the left and green on the right. A changed wire has a darker band along it. If an instruction box, such as a Timer or a Copy, keeps its kind, only the values that changed are marked.
- Both panes scroll together. The output column stays at the right edge of each pane, and only the contacts scroll sideways. To see the rest of a wide rung, use the bar under the panes, <kbd>Shift</kbd> with the mouse wheel, or the left and right arrow keys.
- A thin grey bar such as **▲ 5 more** counts the unchanged rungs hidden above or below. Click it to show up to 5 of them in both panes. <kbd>Tab</kbd> moves to the bars, and <kbd>Enter</kbd> or <kbd>Space</kbd> presses one.
- Rest the pointer on a rung to see its pyrung code, and the whole text of a name or comment that ends in "…". Right-click a rung and choose **Copy pyrung code** to copy the code.
- **Copy Diff**, or **Copy this difference** when you right-click a changed rung, copies the difference as markdown. Paste it into a chat or an issue to ask about it.

To paste your edits into CLICK:

1. Click **Review Changes** in the main window (or **Workspace > Review Changes**). ClickNick first stages your edits to `src/plc/tags.py` in the Address Editor.
2. If the **Tags** card is not **Synced**, Review Changes starts there. Click **Sync** before you paste, so that the pasted rungs show their nicknames.
3. Select a program. ClickNick puts the step's new rungs on the clipboard. The card and the strip tell you which rungs to select and paste over in CLICK's ladder editor. For new rungs, it tells you which rung's number to click and what to choose when you press <kbd>Insert</kbd>. If your text only removes rungs, the card tells you which rungs to delete.

    - **Select one rung:** click its number at the left of the ladder. CLICK shades the rung. If you only click into the rung's logic, CLICK pastes above the rung and keeps the old rung below. The program then holds both rungs.
    - **Select several rungs:** click the first rung's number and press <kbd>Shift</kbd>+<kbd>Down</kbd> until the last rung is shaded too. Select all the rungs that the step names.
    - **Check the selection with <kbd>Ctrl</kbd>+<kbd>C</kbd>, if you want:** after you select the rungs in CLICK, press <kbd>Ctrl</kbd>+<kbd>C</kbd>. For new rungs, copy the new empty rung. If the copy matches the red rungs, a green ✓ shows and ClickNick puts the new rungs back on the clipboard. Then press <kbd>Ctrl</kbd>+<kbd>V</kbd>, or <kbd>Delete</kbd> in a step that deletes rungs. If it does not match, the bold line says what you copied.
    - **Check by eye:** check that the rungs you selected match the red rungs. If they do not match, do not paste or delete. The change may already be in CLICK.
    - **Load rungs** puts the new rungs on the clipboard again, after you copied something else. It turns blue once the clipboard no longer holds them.
    - **Delete rungs:** select them and press <kbd>Delete</kbd>. If you only click into a rung's logic, <kbd>Delete</kbd> removes the instruction under the cursor, and the rung stays.
    - **Paste into an empty program:** click rung 1's number before you paste. If you click lower down the empty ladder, CLICK can keep empty rungs above the pasted ones.

4. Paste in CLICK with <kbd>Ctrl</kbd>+<kbd>V</kbd> and wait for the rungs to appear.
5. Click **Next**, in ClickNick or on the strip, and work down the program in order, so each step's rung numbers match what CLICK shows.
6. Save in CLICK. As CLICK saves what you pasted, each card moves into the **Up to date** group at the bottom of the list. The window closes once CLICK has saved all of it.

### Take or skip a difference

Each pane has a choice on its heading. **Use change** on the right pane is chosen at the start, so the paste brings in the difference. To leave a difference out, choose **Keep as is** on the left pane, or click the number of one of its colored rungs. CLICK keeps what it has there. Once you click **Next** past a difference, you can no longer skip it.

**◀ ▶** (<kbd>Alt</kbd>+<kbd>Up</kbd>/<kbd>Alt</kbd>+<kbd>Down</kbd>, or <kbd>F7</kbd>/<kbd>Shift</kbd>+<kbd>F7</kbd>) go through every difference, program by program.

### Options

The **Options** button at the top holds these settings, and **Show nicknames in math**:

- **Copy:** when many rungs changed, switch from **Changed rungs** to **Whole program**. This clears a program in CLICK and pastes it in one piece, which is quicker.
- **Ignore comment spacing** is on each time the window opens. Spaces at the start or end of a line, and blank lines at the start or end of a comment, then do not count. Turn it off to paste spacing changes too.

### Things to know

- A whole-program copy keeps CLICK's version of any difference you skipped, and of any rung that counts as the same.
- ClickNick cannot read some rung comments, most often text in a script other than Western or simplified Chinese. The workspace leaves them out, and Review Changes asks before a paste or a delete would erase one in CLICK.
- If you run Review Changes again before CLICK saves, it goes on from what you pasted. If you have edited the pasted rungs since, it copies that program whole.
- A red card is a program whose copy in CLICK holds an old encoding from an older ClickNick. CLICK runs that encoding differently from how it reads it, so paste the program again. A red card can also mean that ClickNick cannot read one of the program's rungs. See [A rung that ClickNick cannot read](#unreadable-rung).
- To throw your edits away or get them back, see [Backups and Reload from CLICK](#backups-and-reload-from-click).

### From the command line

`clicknick-cli rung diff` shows your edits to `src/plc/` and why each rung differs: logic, comment, an old encoding in CLICK or unreadable in CLICK. It opens no window and stages nothing.

After you save in CLICK, `clicknick-cli rung verify` says how many of the rungs that `rung apply`, or the Workspace's **Review Changes** button, staged are in CLICK. It lists the missing rungs. It exits with code 1 if a rung is missing, if CLICK has extra rungs in a program that you exported, or if ClickNick cannot tell.

ClickNick remembers only the last time that you staged rungs. It forgets the staged rungs when it closes or connects to another project.

### Compare with another folder or CLICK window

The same window compares CLICK's program with other ladder, so you can take only some of the differences.

- **Ladder > Compare with > Folder** opens it on any folder of ladder CSVs, such as a program exported from pyrung or a copy of another PLC.
- **Ladder > Compare with > Other CLICK window** does the same with what another open CLICK window last saved.

For another CLICK window, the nicknames and the deletion of programs it lacks start out with **Keep as is** chosen on the left pane. ClickNick never writes a folder's nicknames to CLICK's database directly. **Stage nicknames** stages them in the Address Editor, and **Sync and Close** there writes them.

## A rung that ClickNick cannot read { #unreadable-rung }

Rarely, ClickNick cannot read a rung from CLICK. Check Program, the Simulator and the Address Editor's filters then work only up to that rung, and Review Changes does not paste until you fix it. Each one names the rung.

To fix it, click the rung's number in CLICK to select it. Paste the rung again from your own copy of the program, and save.

In the workspace, `src/plc/` holds an `undecoded(...)` call in place of the rung. You can also write the rung's logic there in place of the call.

## A rung that CLICK's Syntax Check refuses { #refused-rung }

CLICK can save a rung that its Syntax Check refuses, such as a bridge. Check Program, the Simulator and the Address Editor's filters then work only up to that rung. Each one gives CLICK's reason, and the rung's program and number. If ClickNick cannot find the number, it says "a rung of" the program.

To fix it, redraw the rung in CLICK until its Syntax Check passes, and save.

In the workspace, `src/plc/` holds an `as_drawn(...)` call with the rung's rows in place of the rung. Review Changes writes it back as CLICK drew it.

## Share a copy without names { #export-stripped-project }

**Help > Export Stripped Project...** saves a copy of the open project that you can share. Choose a parent folder. ClickNick writes the copy to a `stripped_project` folder inside it. That folder must be new or empty.

The copy is a pyrung project, like the workspace, with a `csv/` folder. ClickNick builds it from the program that CLICK last saved and from CLICK's database. Save in CLICK and Sync first, because edits that you have not saved or synced are not in the copy.

| Removed or replaced | Kept |
|---|---|
| Nicknames and Address Comments | Addresses and Retentive settings |
| Rung comments | Rungs and their order |
| The PLC name and the project name | Numeric startup values |
| Subroutine names, which become Sub1, Sub2 and so on | |
| TXT startup values, where each character becomes x | `$hh` character codes |
| Text in instructions, where each character becomes x | Numbers in instructions |
| IP addresses, which become 0.0.0.0 | Ports |

Some rungs may be missing from the copy. A message then names each one and says why. If you run the copy, the rungs after a missing rung in that program may not run.

If ClickNick cannot export the program, it writes nothing, and the message says what to change. To keep your own project as it is, save it under another name in CLICK and make the change there.

## Where ClickNick writes { #where-clicknick-writes }

ClickNick does not directly edit the `.ckp` file. It works through the files that CLICK uses while a project is open. Nothing becomes part of the project until you save in CLICK. ClickNick is beta software, so review your changes before you do.

- Nickname and comment tools read and write CLICK's temporary `SC_.mdb` working database. After a Sync, ClickNick makes CLICK redraw the nicknames in its ladder, and CLICK's Open dialog shows for a moment. To turn that off, untick **Tools > Redraw Ladder in CLICK > Auto on Sync**, and choose **Tools > Redraw Ladder in CLICK > Now** when you want the new names.
- Data View tools read and write `.cdv` files. After you save a Data View, close it in CLICK if it is open there, then save the project in CLICK. A new Data View is imported into CLICK by hand.
- Ladder text edits stay in the workspace until you paste them through Review Changes.
- The Tag Browser is built from nickname data and stores nothing.
- The Simulator saves its switches, analog values, forces and bench links in `%LOCALAPPDATA%\ClickNick\simulator\<PLC name>.toml`, or in `simulator.toml` in the workspace. In the workspace, `simulator.toml` also names the PLC data file that you loaded last.
- When you save a PLC data file in the Simulator, ClickNick copies it to `tests/data/<date>-<kind>-<name>.csv` in the workspace, and writes your note beside it in a `.md` file with the same name.
- **Stop recording** in the Simulator saves the recording in the workspace's `tests` folder, as `recording.rec` or the next free name, such as `recording-2.rec`. A Console `record save` with no file name writes `<name>.rec` at the workspace root, and it replaces a file of that name. A build never replaces the `.rec` files in either folder.

## Database connection

ClickNick uses an installed Access ODBC driver when available, or Windows' built-in Jet engine through 32-bit PowerShell. Selection is automatic.

If connecting fails, open **Help > About ClickNick > Test Connection**. Choose the project's MDB file if prompted. The test checks read access and reports which connection worked. Use **Copy System Info** to include the result in a [support issue](https://github.com/ssweber/clicknick/issues).

On managed computers, PowerShell restrictions may block Jet. Your administrator can check the reported error or provide a compatible Access ODBC driver.

### Connection options

For troubleshooting, close ClickNick and launch with a specific option:

| Command | Behavior |
| --- | --- |
| `clicknick --db-backend auto` | Prefer Access ODBC, fall back to Jet (default). |
| `clicknick --db-backend jet` | Use Jet even if Access ODBC is installed. |
| `clicknick --db-backend odbc` | Use Access ODBC only. |
| `clicknick --db-backend none` | Use CSV mode. |

Forced `jet` and `odbc` modes report errors instead of switching connections. You can also set `CLICKNICK_DB_BACKEND` to one of these values. The command-line option takes precedence.

### CSV mode

Load a nickname CSV manually, or save a copy of CLICK's project CSV when offered. CSV mode supports autocomplete and CSV editing, but does not sync changes with CLICK's database. Check Program, Simulate, and workspaces require a database connection.

## Project support

- [Report a bug or request a feature](https://github.com/ssweber/clicknick/issues)
- [Ask a question or share an idea](https://github.com/ssweber/clicknick/discussions)
- [Read the changelog](https://github.com/ssweber/clicknick/blob/main/CHANGELOG.md)
- [View the source](https://github.com/ssweber/clicknick)
