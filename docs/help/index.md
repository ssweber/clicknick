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

**Choose Checks** sets which checks run. Until you pick a workspace folder, **Save and Run** saves your defaults in `%LOCALAPPDATA%\ClickNick\check-defaults.toml`. Every program without a workspace folder uses them. Until you change them, they are pyrung's core checks.

When you create or open a workspace that has no check settings, ClickNick copies your defaults into `[tool.pyrung.check]` in the workspace's `pyproject.toml`. With a workspace open, **Save and Run** writes to that file and leaves your defaults alone. The window shows where it saves. Settings that a workspace already has stay when ClickNick generates the workspace again.

```toml
[tool.pyrung.check]
extend-select = ["CMP"]
ignore = ["CMP_STATIC_ON_LEFT"]
```

Leave out `select` to start from pyrung's core checks. `extend-select` adds checks, and `ignore` removes them. A `select` replaces the core checks. A prefix such as `CMP` also matches the checks that later pyrung versions add. `clicknick-cli check` uses the same settings.

## Simulator

Run the saved program without the PLC, and keep it current as you edit.

1. Save in CLICK, then click **Simulate**. The Simulator draws your hardware from System Configuration. It reads the saved ladder files, not unsaved edits.
2. Flip the CPU to **RUN** and work the switches, or step one scan at a time.
3. Right-click a point to ask about it: **Why is it ON?** (or OFF) on any input or output, and on outputs **Show simplified logic** and **How (experimental)** to turn it on or off. The question runs in the Console, so you see the command it used.
4. Force a point from the same right-click menu (**Force ON** / **Force OFF**, or **Force value...** on an analog channel; **Release force** undoes it), or double-click an output to force it the other way from what it shows.
5. Change the ladder and save in CLICK. The simulation keeps running the program it has, as a PLC does until you load a new one. The Simulator offers you the new program. Choose how to load it:
    - In RUN, **RUN Time Edit** loads the program and keeps every value, timer and force. **Stop and Write** goes through STOP and back to RUN. It keeps retentive values and forces and clears the rest.
    - In STOP or while stepping, **Write** loads the program and keeps the values and the mode.

When you edit the workspace's ladder source (`src/plc/`), the Simulator offers the new program the same way. In the Console, `reload` loads it too.

- If a save does not convert, the old program keeps running. The Simulator tells you why.
- A force stays on its address. If the nickname of a forced internal address moved to another address, the force is released. A [bench link](#bench-links) follows its nicknames.
- Before you choose, the Simulator lists the forces that it will release and the links that moved with a nickname. Afterwards it tells you what it kept.
- **Restart** on the Simulator's toolbar starts over from what the workspace holds now (CLICK's last save and any edits). It starts from power-on values or your [PLC data file](#plc-data-file), in the same mode, and keeps your switches, forces and bench links.
- The simulation keeps running after you close the Simulator, so the Data View Editor or an HMI can stay connected. To stop it, click **Stop** beside the Test heading in the main window. That heading also shows whether the simulation is running (**Test - Sim on :502**). If another program already uses Modbus port 502, the Simulator offers **Change port...**.

Each thing you do on the panel appears in the Console as a green `#` line with the matching command, such as `# force Motor_Run false`. This teaches you the Console's commands as you use the panel.

### The Console

The Console is the pane at the bottom of the Simulator. <kbd>Ctrl</kbd>+<kbd>`</kbd> shows or hides it, and **Pop out** gives it its own window. It takes pyrung's Console commands: type `help` for the list, or see [Console commands](https://pyrung.com/pyrung/guides/console/).

Two to start with:

```text
why Motor_Run
how Motor_Run
```

When the motor is off, `why Motor_Run` tells you what is holding it off. It shows the rung that drives the motor and the contacts that are not made. `how Motor_Run` searches for inputs you can set to turn the motor on. It answers with steps, such as "Set Start_PB=True", and shows what changed after each one. `how` can take a few minutes. On real programs it sometimes stops without an answer.

### Bench links

On the real machine, an output often comes back as an input. A valve coil drives a cylinder, and the cylinder's limit switch turns on a moment later. A bench link makes an output drive an input in the Simulator, with a delay, so you do not have to flip the switch by hand. A bench link is not in your CLICK project. It stays in the Simulator's settings between runs.

To make one, drag from an output's label to an input, or from an input to an output. You can also right-click the input and choose **Link to the tag that drives it...**. The input then shows a chip with its driver in place of a switch, and the chip counts down while the delay runs. The **Wiring** menu lists the links. You can turn them off or discard them there.

If a tag's comment declares a link, the Simulator shows it as a program link with a blue chip. A bench link has a purple chip. Right-click an input that has a program link to change the link on the bench, or to cut it and simulate a failed sensor. **Save link to project** on a bench link writes the link into the input's comment. Sync in the Address Editor. When the Simulator loads the program from that Sync, the program declares the link, and the Simulator drops the bench copy.

The simulation can link only an address that a rung names. A slot that a rung reaches only through a range, such as X005 in `pack_bits(X003..X010, DS1)`, does not count. A bench link on any other address waits, and the **Wiring** menu shows it as `bench, waiting`. To apply it, name the address in a rung and write the program to the simulation.

### PLC data file

The simulation starts from power-on defaults. To start from the controller's live values instead, save a data file in CLICK with **PLC > Read Data from PLC... > All > Save**, then pick it with **PLC Data...** in the Simulator. The Simulator also sets the switches and analog values from that file. The file is not the nickname CSV. Whenever the file changes while the simulation runs, the simulation starts over from what the workspace holds now.

CLICK writes a comma in a Text value without quotes. When the comma is next to an empty Text address, the Simulator cannot tell what some Text addresses hold. It starts those addresses at their power-on values, loads the rest of the file, and names them in its message. To load them too, replace the comma in their Text values in CLICK and save the file again.

## Workspaces

### Workspace files

A workspace is a folder that ClickNick links to your open project. Until you pick one, ClickNick uses a temporary folder. To keep the work with the machine, pick a real folder from the Workspace controls. A small `.clicknick.toml` in it holds the CLICK PLC name, so ClickNick reconnects the same folder when you open that project again.

On every CLICK save, ClickNick refreshes `src/plc/` (your ladder as Python), `csv/` (the CLICK snapshot it was built from), nickname data, and its generation scripts. Files you add are left alone.

### Backups and Reload from CLICK

If you edited `src/plc/` and a CLICK save is about to replace it, ClickNick copies it to `backup/src/plc/` first. It does the same when you pick an existing workspace whose `src/plc/` holds edits. The backup that was already there moves to `backup/older/<time>/src/plc/`. ClickNick keeps the last 5 backups.

- **Restore Edits from Backup...**, in the Workspace's **Options** menu and in Review Changes' **Options** menu, puts back the newest backup. Then Review Changes opens on the restored edits. `clicknick-cli restore` does the same.
- `clicknick-cli restore list` lists the older backups, and `clicknick-cli restore <time>` puts one back.
- Before a restore, ClickNick backs up any edits in `src/plc/` that no backup holds.
- **Reload from CLICK** throws the workspace's edits away and restores the saved CLICK version. It takes the same backup first, and it closes Review Changes.

## Review Changes

Edits to the ladder text go back into CLICK through **Review Changes**. It draws CLICK's rungs and yours as CLICK draws them, and walks you through each paste in CLICK's ladder editor.

- **The list** on the left shows each file as a card, with a grey line such as **15 rungs · 4 changed**. Click a card, or use the arrow keys, to choose a file. Drag the divider beside the list to make it wider or narrower.
- **The bold line** at the top says what to do in CLICK at the current step. It starts with the mark of the <kbd>Ctrl</kbd>+<kbd>C</kbd> check.
- **The panes** sit under the bold line, side by side. **In CLICK now** on the left shows CLICK's rungs, with CLICK's nicknames. **After the paste** on the right shows the rungs that replace them, with the nicknames that you have after the paste. Each rung has the number that CLICK shows at that step.
- **The toolbar** at the bottom holds **◀ Difference 1 of 3 ▶**, **Copy Diff** and the step's buttons. The blue button, at the bottom right, does the step.
- **The full card** opens above the toolbar when you click **Steps ▴** or press <kbd>F1</kbd>. It says what to do as numbered lines. Once you open or close it, it stays that way. It also opens for a step that asks you to decide something. In a low window it stays closed until you open it.

In the panes:

- Each rung sits across from the same rung on the other side. A grey gap sits across from a rung that only one side has.
- In a changed rung, the contacts, instructions and comment that differ have a darker background: red on the left and green on the right. A changed wire has a darker band along it. If an instruction box, such as a Timer or a Copy, keeps its kind, only the values that changed are marked. A change that Review Changes does not count has no mark. Brackets that leave a Math formula the same do not count. Neither do leading zeros of a hex constant, such as `000Fh` and `Fh`, in a Compare contact or in a Copy into DH.
- Both panes scroll together. The output column stays at the right edge of each pane, and only the contacts scroll sideways. To see the rest of a wide rung, use the bar under the panes, <kbd>Shift</kbd> with the mouse wheel, or the left and right arrow keys. If a change is out of view to the side, a yellow line under the panes says so until you have seen it.
- A thin grey bar such as **▲ 5 more** counts the unchanged rungs hidden above or below. Click it to show up to 5 of them in both panes. <kbd>Tab</kbd> moves to the bars, and <kbd>Enter</kbd> or <kbd>Space</kbd> presses one.
- Rest the pointer on a rung to see its pyrung code, and the whole text of a name or comment that ends in "…". Right-click a rung and choose **Copy pyrung code** to copy the code.
- **Copy Diff**, or **Copy this difference** when you right-click a changed rung, copies the difference as markdown. You can paste it into a chat or an issue to ask about it. It holds a `diff` block of pyrung code, with CLICK's rungs on lines that start with `-` and the new rungs on lines that start with `+`. Copy works only on a difference that CLICK does not have yet. In a narrow window, the toolbar hides **Copy Diff**. Right-click a changed rung instead.

To paste your edits into CLICK:

1. Click **Review Changes** in the main window (or **Workspace > Review Changes**). ClickNick first stages your edits to `src/plc/tags.py` in the Address Editor.
2. If the **Tags** card is not **Synced**, Review Changes starts there. The right side shows the Address Editor's table of the edits that CLICK's database does not have yet. You can change them there. Click **Sync** to write them, and Review Changes goes on to the rungs. Sync before you paste, so that the pasted rungs show their nicknames. **Next** goes on to the rungs without a Sync.
3. Select a program. The card tells you which rungs to select and paste over in CLICK's ladder editor. It shows each rung number and each key in a small box, such as **19** and <kbd>Ctrl+V</kbd>. For new rungs, it tells you which rung's number to click and what to choose when you press <kbd>Insert</kbd>. If your text only removes rungs, the card tells you which rungs to delete.

    - **Select one rung:** click its number at the left of the ladder. CLICK shades the rung. If you only click into the rung's logic, CLICK pastes above the rung and keeps the old rung below. The program then holds both rungs.
    - **Select several rungs:** click the first rung's number and press <kbd>Shift</kbd>+<kbd>Down</kbd> until the last rung is shaded too. Select all the rungs that the step names.
    - **Check the selection with <kbd>Ctrl</kbd>+<kbd>C</kbd>:** after you select the rungs in CLICK, press <kbd>Ctrl</kbd>+<kbd>C</kbd>. ClickNick compares CLICK's copy with the red rungs under **In CLICK now**. For new rungs, select the new empty rung and copy it. If the copy matches, the mark turns into a green ✓, ClickNick puts the new rungs on the clipboard, and **Next** becomes the default button. Then press <kbd>Ctrl</kbd>+<kbd>V</kbd>, or <kbd>Delete</kbd> in a step that deletes rungs. If the copy does not match, the mark is a red ✗, and the bold line says what you copied, such as one rung too many. Select the rungs again and press <kbd>Ctrl</kbd>+<kbd>C</kbd> again.
    - **Check by eye:** **Copy** puts the new rungs on the clipboard with no check. Then check that the rungs you selected match the red rungs. If the window is not tall enough to show them all, a yellow line counts the ones out of view. If the rungs do not match, do not paste or delete. The change may already be in CLICK. An amber ✓ means that CLICK has the same rungs in another place too, so ClickNick cannot tell which ones you selected. A grey **?** means that ClickNick cannot tell at all. In both cases, check the rung numbers, and then click **Copy**.
    - **Delete rungs:** select them and press <kbd>Delete</kbd>. If you only click into a rung's logic, <kbd>Delete</kbd> removes the instruction under the cursor, and the rung stays.
    - **Paste into an empty program:** click rung 1's number before you paste. If you click lower down the empty ladder, CLICK can keep empty rungs above the pasted ones.

4. Paste in CLICK with <kbd>Ctrl</kbd>+<kbd>V</kbd> and wait for the rungs to appear.
5. Click **Next** and work down the program in order, so each step's rung numbers match what CLICK shows. If you leave a step after **Copy** without **Next**, ClickNick asks whether you pasted the rungs.
6. Save in CLICK. Cards turn **Up to date** as CLICK saves what you pasted, and the window closes once CLICK has saved all of it.

### Take or skip a difference

Each pane has a choice on its heading. **Use change** on the right pane is chosen at the start, so the paste brings in the difference. To leave a difference out, choose **Keep as is** on the left pane, or click the number of one of its colored rungs. CLICK keeps what it has there. Once you click **Next** past a difference, you can no longer skip it.

**◀ ▶** (<kbd>Alt</kbd>+<kbd>Up</kbd>/<kbd>Alt</kbd>+<kbd>Down</kbd>, or <kbd>F7</kbd>/<kbd>Shift</kbd>+<kbd>F7</kbd>) go through every difference, program by program. While you look at another difference, the card has no **Copy** or **Next**. **Go to the current step** brings them back.

### Options

The **Options** button at the top holds these settings, and **Show nicknames in math**:

- **Copy:** when many rungs changed, switch from **Changed rungs** to **Whole program**. This clears a program in CLICK and pastes it in one piece, which is quicker. The step tells you to select every rung from rung 1's number, delete them, and paste. The switch stays as you left it.
- **Ignore comment spacing** is on each time the window opens. Spaces and tabs at the start or end of a line, and blank lines at the start or end of a comment, then do not count. A changed word, a moved line break or a blank line added in the middle still counts. Turn the option off to see and paste spacing changes too. If a rung differs in some other way, pasting it also replaces its comment, spacing included, and the card names that rung. Changing the option starts the review over and clears your skips and done marks. If there are any, the window asks first.

### Things to know

- A whole-program copy keeps CLICK's version of any difference you skipped, and of any rung that counts as the same. If ClickNick cannot read every rung of CLICK's copy, it writes the folder's version of the whole program instead.
- ClickNick cannot read some rung comments. Most often, such a comment holds a character outside ASCII in a font whose script is not Western or Chinese GB2312. ClickNick leaves that comment out of the workspace, so Review Changes shows the rung as unchanged. Before a paste or a delete erases such a comment in CLICK, Review Changes asks you, and names the rung. When a step deletes such a rung, or the whole program, the button reads **Delete…**, such as **Delete rung 3…**. Click it and answer the question before you delete anything in CLICK.
- If you run Review Changes again before CLICK saves, it goes on from what you pasted. If you have edited the pasted rungs since, it copies that program whole.
- If CLICK saves before you finish, the window stays open and you can keep pasting.
- If the rungs that you select hold an End or a Return that the paste does not bring back, the card warns you. Check that you want to remove that End or Return.
- A red card is a program whose copy in CLICK holds an old encoding from an older ClickNick. CLICK runs that encoding differently from how it reads it, so paste the program again. A red card can also mean that ClickNick cannot read one of the program's rungs. See [A rung that ClickNick cannot read](#unreadable-rung).
- To throw your edits away or get them back, see [Backups and Reload from CLICK](#backups-and-reload-from-click).

### From the command line

`clicknick-cli rung diff` shows your edits to `src/plc/` and why each rung differs: logic, comment, an old encoding in CLICK or unreadable in CLICK. It opens no window and stages nothing.

After you save in CLICK, `clicknick-cli rung verify` says how many of the rungs that `rung apply`, or the Workspace's **Review Changes** button, staged are in CLICK. It lists the missing rungs. It exits with code 1 if a rung is missing, if CLICK has extra rungs in a program that you exported, or if ClickNick cannot tell. A program that only CLICK has does not change the exit code. The count can be too low, for example if you edited another rung of the same program in CLICK.

ClickNick remembers only the last time that you staged rungs. It forgets the staged rungs when it closes or connects to another project.

### Compare with another folder or CLICK window

The same window compares CLICK's program with other ladder, so you can take only some of the differences.

- **Ladder > Compare with > Folder** opens it on any folder of ladder CSVs, such as a program exported from pyrung or a copy of another PLC.
- **Ladder > Compare with > Other CLICK window** does the same with what another open CLICK window last saved.

For another CLICK window, the nicknames and the deletion of programs it lacks start out with **Keep as is** chosen on the left pane. ClickNick never writes a folder's nicknames to CLICK's database directly. **Stage nicknames** stages them in the Address Editor, and **Sync and Close** there writes them.

## A rung that ClickNick cannot read { #unreadable-rung }

Sometimes ClickNick cannot read a rung from CLICK. The workspace's `src/plc/` then holds an `undecoded(...)` call in place of that rung. Inside a For loop, it holds an empty rung instead.

- **Check Program** checks only the rungs before it in that program. The report names that rung at the top. `clicknick-cli check` names it in a `NOTE:` line.
- **The Simulator** runs that program only up to that rung. The PLC runs the rungs after it. While the program runs, a notice at the top of the Simulator names the rung. If only the rungs after it use an X or Y point, the panel can leave that point out. If the rung is inside a For loop, the Simulator does not run the program, and it tells you why.
- **The Address Editor's filters** that read the program, such as `input:` and `upstream:`, look only at the rungs before it in that program. A notice above the table names the rung. A rung inside a For loop does not limit them.
- **Review Changes** shows the program's card in red. While `src/plc/` holds an `undecoded(...)` call, Review Changes refuses every program, and its message names the rung. If the rung is inside a For loop, Review Changes refuses only that program.

To fix it, click that rung's number in CLICK to select the rung. Then paste the rung again from your own copy of the program, and save. If you only click into the rung's logic, CLICK pastes above the rung and keeps it.

You can also write the rung's logic in `src/plc/` in place of the `undecoded(...)` call. The Simulator's notice then goes away when you write the program, and Review Changes copies that program only whole. Do not delete the call and leave nothing in its place. Copying that program whole would delete the rung in CLICK, so Review Changes refuses it. To delete the rung, click its number in CLICK and press <kbd>Delete</kbd>. Then save.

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

Some rungs may be missing from the copy. A message then names each one and says why. If the rung **may hold private text that ClickNick cannot find**, ClickNick leaves out the whole rung. Home, Position and Velocity are examples. An `undecoded(...)` marker stands in place of most missing rungs. If you run the copy, the rungs after a marker in that program do not run. In a For loop, an empty rung stands in place of a missing rung, and the rungs after it still run.

If ClickNick cannot export the program, it writes nothing, and the message says what to change. To keep your own project as it is, save it under another name in CLICK and make the change there.

## Where ClickNick writes { #where-clicknick-writes }

ClickNick does not directly edit the `.ckp` file. It works through the files and workflows CLICK exposes while a project is open. ClickNick is beta software. Review Address Editor, Data View, and ladder changes before you save in CLICK.

- Nickname and comment tools read and write CLICK's temporary `SC_.mdb` working database. Those changes become part of the project only when you save in CLICK.
- After a Sync, ClickNick makes CLICK redraw the nicknames in its ladder. It opens CLICK's **File > Import > Nickname** and cancels it. Nothing is imported, and CLICK reads every nickname again from `SC_.mdb`. CLICK's Open dialog shows for a moment. CLICK then counts the project as changed, so when you close CLICK, it asks you to save the project with the new nicknames.
    - If CLICK has a dialog open, ClickNick leaves CLICK alone and tells you. Close the dialog, then choose **Tools > Redraw Nicknames in CLICK**.
    - If you turn off **Tools > Redraw Ladder on Sync**, CLICK does not redraw after a Sync. Choose **Tools > Redraw Nicknames in CLICK** when you want the new names in CLICK's ladder. ClickNick remembers the setting.
- The Data View Editor reads and writes `.cdv` files. When it saves a file into the DataView folder of the connected CLICK window, ClickNick runs the same redraw, so CLICK asks you to save the project when you close it.
    - Without the redraw, CLICK closes without asking, and the change is lost. If you turned off **Tools > Redraw Ladder on Sync**, save the project in CLICK before you close it.
    - CLICK keeps only the Data Views that its project already has. It ignores a new `.cdv` file in that folder. Import a new Data View in CLICK by hand.
    - If CLICK has that Data View open, ClickNick warns you after the save. Close the Data View in CLICK before you save the project in CLICK. Otherwise CLICK writes its own copy over your changes.
- Ladder text edits stay in the workspace until you review them in Review Changes and paste the ones you choose through CLICK's own ladder editor.
- The Tag Browser is built from nickname data and stores nothing.
- The Simulator saves switch positions, analog values, forces and bench links in `%LOCALAPPDATA%\ClickNick\simulator\<PLC name>.toml`, or in `simulator.toml` inside the workspace once you set one up.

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
