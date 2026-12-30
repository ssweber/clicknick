"""Drive CLICK v4 unattended: paste a ladder CSV into a new project, check it, save it, decode it.

    uv run python devtools/click_runner.py paste CSV --out DIR [--add-end] [--record]
    uv run python devtools/click_runner.py record --out DIR
    uv run python devtools/click_runner.py try CASES.json --out DIR [--wire] [--keep]
        [--resume PREV_DIR] [--stop-after N] [--record]
    uv run python devtools/click_runner.py import CSV --out DIR [--each-row] [--record]
    uv run python devtools/click_runner.py export-nicknames --out DIR [--import CSV]
        [--offline] [--open-first] [--write SCRIPT] [--reopen] [--record]
    uv run python devtools/click_runner.py reopen --out DIR [--ini-add LINES] [--record]
    uv run python devtools/click_runner.py read-data --out DIR [--record]
    uv run python devtools/click_runner.py picker --out DIR [--key KEY ...] [--ok | --cancel]
        [--offline] [--record]
    uv run python devtools/click_runner.py new --cpu MODEL|none --out DIR [--record]
    uv run python devtools/click_runner.py draw STEPS.json --out DIR [--cpu MODEL|none]
        [--record]

The runner starts its own CLICK. In every mode but ``new`` and ``draw``, it connects to the one
PLC on the LAN, so the new project takes that PLC's hardware. It answers "Don't read" to the
question about reading the PLC's project. ``paste`` then pastes the CSV into the main program and
runs Syntax Check. It saves the project as ``DIR/<CSV name>.ckp`` and copies CLICK's Scr*.tmp
files and Project.ini into ``DIR/click/``. It disconnects, closes CLICK and decodes
``DIR/click/`` into ``DIR/csv/``.

``paste --add-end`` adds an unconditional end() after the CSV's last rung, unless that rung is
one already (``ends_unconditionally``). The added rung is ``END_ROW``: a wire across columns A to
AE, and end() in AF. The runner writes the CSV with that rung into ``DIR/pasted.csv`` and pastes
that file. ``added_end`` in result.json says whether the runner added the rung.
``rungs.pasted`` in result.json counts the added rung, and the runner checks that the saved
main program holds it too. Without ``--add-end``, the runner pastes the CSV as it is. So a CSV
that tests END itself reaches CLICK exactly as written.

``record`` connects the same way and dumps every window of CLICK (JSON and PNG) into
``DIR/record/`` at each step. It then disconnects and ends CLICK. The project was never
saved, so the runner terminates CLICK instead of closing it. ``paste --record`` and
``try --record`` dump the same way. A PNG is a picture of the screen where the window is,
so anything that lies over CLICK there is in it.

``try`` asks CLICK's instruction dialogs whether they accept an instruction (``CASES``).
Once connected, it copies the new project's SC_.mdb to ``DIR/SC_.mdb``. From the copy it
reads the nicknames of the addresses that CASES.json lists under ``nicknames``. A new
project's SC_.mdb holds few nicknames. In one live run, it held only SC202, SC203 and
SD13. Then it runs Syntax Check on the empty main program (``baseline_syntax_check``). That
check must name rung 1 for the missing END (C0201).

Then, for each case, ``try`` opens the instruction's dialog from the ribbon's command at the
ladder's cursor. It checks that the buttons and lists that no case sets are in the state that every
case assumes. Each instruction's ``opens_with`` and ``opens_listing`` give that state, such as One
Shot off, Out's type Out/Toggle and Send's CPU Port2. The run stops if the dialog opens in another
state. The runner picks the mode. Then it picks in each list the item that the case's ``choices``
name, in the order of the instruction's lists. A pick in Send's Com Port sets its Function Code
again. The runner does not press a mode button that is already checked, because Math empties its
fields on any click on a type button. To pick an item in a list, it sends Up and Down keys to the
list control only. It fills the fields by WM_SETTEXT, and Send's Server IP Address by
IPM_SETADDRESS. It never sets a field that CLICK fills itself (a timer's or a counter's current
value). It picks the operator of Compare and Search (the mode) after the fields, because a TXT
address hides some operators.

Then it sets the case's ``options``. The case names each option by the label that its button shows
at that moment, by its id, or by the name of its flag in laddercodec (``retained``, ``oneshot``).
CLICK relabels Copy's buttons as the fields change. The runner sets the options that the case wants
checked (1) before those it wants unchecked (0). Pressing a radio button unchecks its pair, so by
the time the runner reaches a radio button that should be unchecked, it already is. A field that the
case asks for may open only after such a press (Copy's Termination code, once its option is
checked). The runner fills that field then.

Once the fields and options are set, the runner reads every list and the mode's radio button again,
because filling a field may change them. If a list no longer shows the item that the case chose, the
runner picks the item once more and reads the list again. A list that the case does not choose must
show what it showed after the picks. The runner does not pick in it. It never presses the mode
again, because Math would empty its fields. The case's ``lists`` holds each list's items, its
selected index, and whether it is visible and enabled. It holds them after the picks (``picked``),
once the fields are filled (``filled``) and after a second pick (``picked_again``). The runner reads
back the fields, every option it set and each field that CLICK fills itself. ``filled_by_click``
names the fields that the case gives but the runner never typed, because CLICK fills them. For
Receive and Send the runner reads back every open field, including the ones that the case leaves as
the dialog filled them. It waits until the dialog is alone and presses OK.

A case is ``not_taken`` when any of these is true:

- a field, list, mode or option is closed for entry (hidden or disabled);
- no option button shows the label that the case names, or more than one visible one does;
- the case asks for a checked radio button to be unchecked;
- a field, list or option reads back something other than what the case asked for, even
  after a list is picked again;
- the mode's radio button is no longer checked once the fields are filled;
- a list lacks the item that the case asked for (Send's Slot0 and Slot1 ports, on a PLC
  without those modules);
- the case names a field that no control holds (a cell of Drum's pattern), or a field that
  has no control in the case's mode;
- a field that CLICK fills itself does not read what the case names.

In that case the runner closes the dialog with Cancel and does not press OK.
The run stops if CLICK does not answer when a field is set or read, because CLICK may have
stalled. It also stops if an option does not read as asked after ``OPTION_PRESSES`` presses.
In one live run, a press was lost. The case's ``controls`` list the dialog's visible buttons,
statics and edits as they are when OK (or Cancel) is pressed.

After OK, CLICK either shows an error box owned by the dialog or closes the dialog. If it shows the
box, the case is ``refused``, and its entry holds the box's code and message. The box's OK and the
dialog's Cancel then close both. CLICK may show a second box after the first box's OK, and the
entry's ``boxes`` then lists them all. If a box is still open 10 s after its OK, the runner presses
OK again (``ok_presses``). If CLICK closed the dialog, the runner runs Syntax Check. The case's
entry keeps the lines of that check whose code the empty program's check did not report. The case is
``accepted`` only when that check names rung 2 for the missing END, as it does when an instruction
sits in rung 1. Otherwise it is ``other``, and that stops the run. Edit > Delete then removes the
instruction, and the next Syntax Check must read as the empty program's did. CLICK may also exit
after OK, before it answers. The run then stops, and the case has no outcome in that run.
``--resume`` records the case as ``crashed``.

All cases run in one CLICK. The runner then disconnects it and ends it, as ``record`` does.
result.json holds one entry per case under ``cases``, in the file's order. After an abort it
keeps the entries that were done before.

``try --wire`` tries each case in a rung of its own, as a program holds it. An output instruction
(Copy, Math, Out, Receive, Search, Send, Timer) is placed behind a contact ``X001``. That contact is
the ribbon's Contact(NO), whose OK leaves the cursor at column B. A contact instruction (Compare,
which ``try`` accepts only with ``--wire``) gets an Out coil ``Y001`` once its dialog closes. ``try
--wire`` wires only the first input and places no Next. So it refuses a cases file that holds a
Counter, Shift Register, Drum or For case, or a retentive Timer case. CLICK's Syntax Check would
report an error for each of them (C0202 for an unwired Reset), and the run would stop. The Syntax
Check of an accepted case must then report no code that the empty program's check did not. After
each case the whole rung is deleted. That includes a contact placed for a case that CLICK refused or
that was not taken. The runner posts a click on rung 1's number in the ladder view, which selects
the rung (``Desktop.click_ladder``), then runs Edit > Delete. ``--resume`` refuses an earlier run
that used ``--wire`` when this run does not, and the other way round.

A case's id is its ``case``, unique in its file. The runner appends each case's entry to
``DIR/cases.jsonl`` as one line as soon as it is known. A run that stops therefore keeps
every answer before the stop. A case that stops the run gets a line too, with the stop under
``stops``, and is the result's ``stopped_at``.

``--resume PREV_DIR`` reads PREV_DIR's ``cases.jsonl`` before CLICK starts. It takes the last
line for each case. Each such entry must ask the same as the case with that id in this
run's file. The runner carries some entries over. That is, it copies them into this run's
``cases`` and ``cases.jsonl`` and does not try those cases again. It carries over a case
that has an outcome. It also carries over a case that stopped ``MAX_STOPS`` runs, where a
stop caused by Ctrl+C does not count. It tries the other cases again, in a CLICK of its
own, and writes each one's line with its earlier stops. If a run stopped after a case was
answered (Delete or the save failed), the answer moves into the stop and the case has no
outcome. With ``--keep``, an accepted case without its save counts as unanswered.

If CLICK exited after a case's OK and before it answered, the case's stop has ``crashed``.
``--resume`` then gives the case the outcome ``crashed`` and carries it over. The runner does
not try the case again, however many times you resume. The entry's ``message`` is the reason
that the crashed run gave ("CLICK exited while waiting for CLICK's answer to case N"). Its
``out`` is the folder of that run. Like ``refused``, the outcome ``crashed`` records what CLICK
did with the case. ``crashed`` in result.json lists the index and id of each case with that
outcome.

``--stop-after N`` ends the run cleanly once it has tried N cases (``stopped_after``).
``left`` counts the cases with no outcome. An unexpected window still stops the run.
Nothing starts a CLICK again by itself.

``try --keep`` also saves the project before each Delete, so that you can read what CLICK
stores for an accepted instruction. It runs File > Save As ``DIR/saves/caseNN.ckp`` (NN is
the case's number). Then it copies CLICK's Scr*.tmp files and Project.ini into
``DIR/saves/caseNN/click/``. With ``--wire``, CLICK's Edit > Copy then also copies rung 1,
and the runner writes the clipboard's CLICK data to ``DIR/saves/caseNN.clip.bin``. If the
clipboard has none, the run stops. Once CLICK has ended (after an abort too), the runner
decodes each copy into ``DIR/saves/caseNN/csv/`` and reads the tags that each instruction
holds, as stored. It decodes the clipboard's file into ``DIR/saves/caseNN.clip.csv``.
The case's ``clip_error`` names what in the clipboard data laddercodec cannot read or
write, or why the data cannot be decoded at all. Each Save As renames the project. So the
runner removes the project's name from a Syntax Check's text before it compares the text
with the empty program's. The runner writes each decoded case's line again with what was
read. If an earlier run's process ended before it decoded its copies, a run that resumes
from it decodes the copies of the cases it carries over. It decodes them into its own
``DIR/saves/caseNN/csv/``.

``import`` imports a nickname CSV through CLICK's own File > Import > Nickname (32900) and
reads what CLICK stored. With ``--each-row`` it then imports each row on its own, in a file
of the CSV's header and that row, byte for byte (``DIR/rows/``). It does this because a row
that CLICK refuses may change another. A row is one line, as CLICK reads it, so a line break
inside quotes ends the row (``split_rows``). Every import picks the mode Delete Existing in
the Open dialog, so CLICK empties the address table first and what it stores is what it made
of that file alone. The runner fills in the path and presses Open. CLICK answers with a box
reading "Completed!" or with its Import Error List, a text that lists each line CLICK could
not take, and why. The runner keeps that text and presses the box's OK. It then waits until
the main window is alone and CLICK's SC_.mdb has been unchanged for ``IMPORT_SETTLE``, and
copies SC_.mdb into ``DIR/mdb/``. Once CLICK has ended (disconnected and ended, as ``try``
ends it), the runner reads each copy through Access ODBC, so a NULL stays None and a text
keeps every character. result.json holds one entry per import under ``imports``
(``Run.import_one``), after an abort too.

``export-nicknames`` exports the nicknames through CLICK's own File > Export > Nickname (32901)
and reads the bytes that CLICK wrote. With ``--import CSV``, it first imports CSV once, as
``import`` does, and result.json holds that import under ``imports``. The runner fills the
export's Save As with ``DIR/click/nicknames.csv`` and presses Save. That file does not exist.
TagDB.dll's save dialogs set ofCreatePrompt, so Windows may ask whether to create it. The
runner presses Yes only if the file is still missing, a text in that box names nicknames.csv,
and its buttons are Yes and No. CLICK then shows a box titled "Export Database". The runner
presses its OK only if the box reads "Completed!" and has no other button. Once the main
window is alone and the file has been unchanged for ``IMPORT_SETTLE``, the runner copies the
file's bytes to ``DIR/export.csv``. The run stops if that has not happened within
``--paste-timeout``. Under ``export``, result.json holds the texts of Windows' box
(``create_prompt``), the text of CLICK's box (``answer``) and what ``export_facts`` reads
in the bytes:

- the size;
- the byte order mark, if any;
- whether the bytes decode as UTF-8 and as CP1252;
- the line ends;
- the first 5 lines, read as Latin-1;
- each character that is not ASCII, with its line, its column and its bytes.

Live runs on 2026-11-18 confirmed the Save As and the "Export Database" box. Neither run saw
Windows' question or a progress window. The comment at ``EXPORT_SAVE`` says what each of the
export's windows rests on.

``export-nicknames --write SCRIPT`` changes SC_.mdb behind CLICK's back, as ClickNick's Sync
does, and then exports. After the import, the runner runs ``python SCRIPT MDB`` with its own
Python. MDB is the SC_.mdb in the temp folder of the CLICK that the runner started. The runner
copies SC_.mdb into ``DIR/mdb/`` before the script (``before_write``), after it (``written``)
and after the export (``exported``). Each copy waits until the main window is alone and
SC_.mdb has been unchanged for ``IMPORT_SETTLE``. result.json keeps the script's exit code
and output under ``write``. The run stops if the script exits with a code other than 0.

``export-nicknames --reopen`` then disconnects CLICK if it is still connected. It saves the
project as ``DIR/saved.ckp``, opens that file by File > Open Project and exports again. The
second export writes ``DIR/reopened/click/nicknames.csv``, and the runner copies it to
``DIR/reopened/export.csv``. result.json keeps it under ``export_reopened``. SC_.mdb is
copied after the first export (``exported``), once the save is done (``saved``) and once the
project is open (``opened``). Under ``mdb_copies``, result.json holds the rows of each copy,
read once CLICK has ended.

``export-nicknames --open-first`` does the same save and open before ``--write``, so that the
script writes into a project that CLICK opened from a file. The save is ``DIR/first.ckp``,
and the copies of SC_.mdb are ``first_saved`` and ``first_opened``. SC_.mdb is copied after
the export too (``exported``).

``export-nicknames --offline`` and ``picker --offline`` never connect. Once the guide has
closed, the runner posts Escape to Startup, as a user closes it, and goes on with the new
project that CLICK opened under Startup. CLICK 3.43 needs this. In live runs on 2026-11-20,
the Conformance PLC refused 3.43's Connect with PTC-019 ("There is already an active
session detected with the PLC"), while v4.00 connected to it at once.

``reopen`` asks what CLICK does with a project's Project.ini. It disconnects, saves the new
project as ``DIR/first.ckp``, adds the ASCII lines of ``--ini-add`` to the end of the
Project.ini in CLICK's temp folder (the runner's own CLICK's), saves as ``DIR/second.ckp``,
opens ``second.ckp`` by File > Open Project (32772; CLICK shows "Project Reading" meanwhile)
and saves it as ``DIR/third.ckp``. At each point (``first``, ``second``, ``opened``,
``third``) the runner copies CLICK's files into ``DIR/<point>/click/``. Under ``points``,
result.json keeps the main window's title, the status bar, Project.ini's text and the PLC
Name that System Configuration (32827) shows (``plc_name``). The runner closes System
Configuration by Cancel, never by OK, because OK saves setup into the project. The first
time, System Configuration shows a notice over itself. The runner closes that notice by
WM_CLOSE.

``read-data`` saves the PLC's data values through PLC > Read Data from PLC (32851). It
presses All, waits until every memory type is checked, presses Read, and enters
``DIR/plcdata.csv`` in CLICK's Save dialog. It then waits until CLICK's reading window has
gone and the file has the same size on two polls in a row. The result names the file under
``files.plc_data``, and ``reading_seen`` says whether the reading window showed. The run
stops if the reading window has shown and gone, the form is back, and no file has appeared
for ``IMPORT_SETTLE``. If the reading window never shows, the runner waits until
``--paste-timeout`` runs out. It only reads from the PLC and never writes to it.

``picker`` copies SC_.mdb, opens Program > Address Picker (32834), CLICK's address editor,
and copies SC_.mdb again once the picker has closed. The copies are ``DIR/mdb/before.mdb``
and ``DIR/mdb/after.mdb`` (``mdb_copies``). The runner makes each copy once SC_.mdb has
been unchanged for ``IMPORT_SETTLE``. It sends (does not post) each ``--key`` to the grid
or, once it shows, to CLICK's in-place editor. A key is one of these:

- a key by name (WM_KEYDOWN and WM_KEYUP);
- ``chars:TEXT`` (WM_CHAR);
- ``text:TEXT`` (WM_SETTEXT);
- ``find:TEXT``, which sets the Find box's text and then sends BM_CLICK to Find.

A sent key has been handled when the send returns, so the next key goes to the row where
the last one left the cursor. The run stops if
CLICK does not answer a key within 5 s, as happens when a key opens a box over the picker
(the abort dump shows the box). It also stops if a window is over the picker after a key.
After each key result.json keeps the editor's text, whether it shows and the hints CLICK
shows under it (``keys``). ``--ok`` closes the picker by OK, and ``--cancel`` closes it by
Cancel. The runner finds each of the two buttons by its text (``_labelled``). With neither
option, WM_CLOSE closes the picker. result.json names the way under ``close``: ``ok``,
``cancel`` or ``wm_close``. If a box shows after the close, the run stops, and the
abort dump shows the box. The runner reads the copies through Access ODBC once CLICK has
ended. ``read-data`` and ``picker`` dump CLICK's windows into ``DIR/record/`` only with
``--record``.

CLICK 4.00 was observed to do the following in the picker. A script that sends keys must
allow for each of them:

- In one run, the editor showed on Initial Value, and Find closed it without moving the
  cursor. The keys after it then edited the editor's row. No one has tried Find while the
  Nickname or Address Comment editor shows. The run stops at a ``find:`` key that comes
  while any editor shows. Send RETURN before it to close the editor.
- Find moves the cursor to the Address column of the row that it finds. From there, two
  RIGHT keys reach Nickname, four reach Initial Value, five reach Retentive and six reach
  Address Comment.
- While Retentive is Yes, Initial Value opens no editor, and a TXT row's Initial Value
  shows "Disable". RETURN on Retentive changed it from Yes to No. A space or ``N`` typed
  there changed nothing.
- On Initial Value, F2 showed no editor. RETURN showed it, with or without F2 before it.
  A Find after that F2 moved the cursor as usual. On Nickname and Address Comment, F2 shows
  it.

``new`` makes a project for the CPU ``--cpu`` through CLICK's new-project wizard. It never
connects. ``--cpu`` must be one of ``CPU_MODELS``, the CPUs that the wizard lists, or ``none``.
Otherwise the runner refuses the run before CLICK starts. The runner presses Start a new
project on Startup. In Select a CPU Module, it sends Home and then Down keys to the list of
CPUs, waits until the list selects the model, and presses OK. For some CPUs, CLICK then shows
User Account Setup. If it shows, the runner presses its Cancel, and the project's admin account
has no password. Once the main window is alone, the runner saves the project as
``DIR/<model>.ckp`` and copies CLICK's Scr*.tmp files and Project.ini into ``DIR/click/``.
pyclickplc's ``read_modules`` then reads the CPU and modules from that Project.ini. The run
stops if that Project.ini names a CPU other than ``--cpu``. The run also stops if the Project.ini
lists a module whose ID pyclickplc does not know.

``new --cpu none`` makes a project with no CPU. In Select a CPU Module, the runner presses
Cancel. CLICK then shows Startup again, with the main window still disabled behind it. The
runner closes Startup with WM_CLOSE. ``--offline`` posts Escape to the first Startup
instead. Each is the way that live runs confirmed for that Startup. The main window is then
alone, on the project that CLICK opened as it started. The runner saves that project as
``DIR/none.ckp``, as for a CPU. The run stops if the saved Project.ini names a CPU.
result.json holds these fields:

- ``cpu``: the model given to ``--cpu``, or null for ``none``;
- ``cpu_list``: the CPUs that the list showed, in its order, or null for ``none``;
- ``user_accounts``: ``cancelled`` if User Account Setup showed, otherwise null;
- ``project``: the CPU, the option slots and the expansion modules that Project.ini names,
  and its ``[Sec21]`` section as CLICK wrote it. ``sec21`` is null when the file has no [Sec21].

Then the runner closes CLICK, and CLICK removes its temp folder. A script can pass
``on_new_project`` to ``Run`` to act on the project while CLICK has it open. ``new`` calls it
after the check, with the run and a ``NewProject``: the model, the project file, CLICK's pid,
its main window and its temp folder. The model is None for ``none``. The call may import a
nickname CSV with ``Run.import_one`` and export the nicknames with ``Run.export``. It must pass
``export`` a folder of its own, because ``DIR/click/`` exists already. It may also paste rungs
with ``Run.paste_payload`` and save the project under another name with ``Run.save_as``. It
may make a second project for the same CPU by File > New Project with ``Run.file_new``. CLICK
keeps the main window and its temp folder, and the new project is not saved. After
the call, the run terminates CLICK instead of closing it. If the call changed the project,
closing could show a save prompt. CLICK's temp folder then stays. If a Scr*.tmp is in CLICK's
temp folder before the save (``scr_before_save``) and the save does not rewrite it, the run
stops, as it does in ``paste``.

``draw`` builds rungs the way a person does in CLICK's ladder editor. It pastes nothing. It
first makes a project offline, as ``new`` does, for ``--cpu`` (default C2-03CPU). Then it
takes the steps in STEPS.json:

    {"subroutines": {"Sub1": [STEP, ...]}, "main": [STEP, ...]}

Each step is one of these:

- ``{"at": "1:2:B"}`` moves the cursor to rung 1, row 2, column B. Rows count from 1, as
  in the status bar. The runner sends Down or Up until the cursor is on that row. Then it
  sends End for AF, or Home for A. For another column, it sends Home if the cursor is to
  the right of it, then Right until the cursor gets there. Right jumps to the next object
  on the row, so it may jump past the column. The step is refused if a key does not move
  the cursor, or moves it past the cell. A live run on 2026-12-05 found that Down from a
  Copy in column AF jumps to the next rung, past the row under the Copy. Down from column A
  goes to that row. So before a step file moves down from a Copy, it moves to column A
  (``{"at": "1:1:A"}``).
- ``{"wire": "right", "to": "1:1:AF"}`` draws a wire with Ctrl and an arrow key (up, down
  or right). Ctrl+Right draws a wire to the next instruction on the row, or to AF.
  Ctrl+Up and Ctrl+Down draw a vertical wire on the left edge of the cursor's cell. The
  step is refused unless the cursor then stands on ``to``.
- ``{"place": "copy", "source": "1", "destination": "DS1"}`` presses a ribbon button,
  fills the dialog that the button opens, and presses OK. CLICK puts the instruction at
  the cursor. The instructions, and the keys that each one needs, are these:

  - ``contact`` (Contact Normally Open): ``address``
  - ``rise`` and ``fall`` (Edge Contact): ``address``
  - ``out``: ``address``
  - ``copy``: ``source`` and ``destination``
  - ``call``: ``subroutine``, picked in the dialog's list
  - ``return`` and ``end``: nothing. They open no dialog. CLICK puts them in column AF of
    the cursor's row at once.

  A contact goes in the cursor's cell, and the cursor moves one column right. An output,
  Return or End goes in column AF of the cursor's row, and the cursor moves there. If the
  cursor ends anywhere else, the step is refused. A CLICK error box after OK also refuses
  the step. The runner then presses the box's OK and the dialog's Cancel.

The runner sends every key to the ladder view of the program that CLICK shows. It sends Ctrl
by making CLICK's thread read Ctrl as held down for that one key (``Desktop.send_ctrl_key``).
After each key, it waits until the cursor pane has shown the same cell for ``KEY_SETTLE``
seconds. A box that a key opens stops the run, and the abort dump shows it.

The runner adds each subroutine (Program > Add New Subroutine Program) and takes its steps.
CLICK shows a new subroutine with the cursor at 1:1:A. Then the runner shows the main program
by WM_MDIACTIVATE to its MDI child. Until the cursor moves, the status bar still shows the
cursor of the subroutine that CLICK showed before. So the runner sends End and Home. Then it
takes the main program's steps.

The first step that CLICK refuses ends the drawing. The runner still runs Syntax Check, saves
the project as ``DIR/drawn.ckp``, copies CLICK's files into ``DIR/drawn/click/`` and closes
CLICK. It then decodes the copy into ``DIR/drawn/csv/``. A refused step does not change the
exit code or ``status``. Only ``refused`` reports it. result.json holds the fields of
``new``, and these:

- ``steps``: one entry per step taken, with its program, its number, the step, the cursor
  before and after it, and the keys sent. ``outcome`` is ``done`` or ``refused``. A refused
  step has a ``reason``. If CLICK refused OK with an error box, ``code`` and ``message``
  hold the box's text;
- ``refused``: the program, number and reason of the refused step, or null;
- ``syntax_check``: the Syntax Check of what was drawn;
- ``drawn``: the project file, the copied files, the CSVs, and the decoded rows of the main
  program (``main``) and of each subroutine (``subroutines``). The rows leave out the CSV's
  header.

Before every Syntax Check (``paste``'s too), the runner empties Output. A result that
reads the same as the one before is then still seen. CLICK ignores a Syntax Check posted
soon after the last one's result showed. CLICK shows nothing that says when it would
accept one. So if Output stays empty while CLICK answers, the runner posts the check again
after ``SYNTAX_REPOST_AFTER`` seconds, up to ``SYNTAX_POSTS`` posts in all.

``DIR`` must not exist or be empty. However the run ends, it ends with ``DIR/result.json``,
and the runner prints that file on stdout. Nothing else goes there. Each step is logged to
``DIR/run.log`` and stderr. The exit code is 0 when the status is ``ok``, 1 when ``aborted``
and 2 when ``refused`` (nothing was started). result.json holds:

- the status, the step reached and the reason;
- the Syntax Check's text with its error and warning counts;
- the rungs pasted and saved (``same`` is true when the saved main program starts with the
  CSV's rungs);
- the PLC that the status bar named once connected (``plc``);
- the status bar's panes at each step;
- the code of a CLICK error box that stopped the run (``click_error``), and the code of one
  met while the cleanup disconnects (``cleanup_click_error``);
- the files written;
- how long each step took.

Rules (scratchpad/roadmap.md, item 4):

- It refuses to start while any CLICK.exe runs or any CLICK window is open, or while the
  input desktop is not ``Default`` (a locked screen). It touches only the CLICK it started.
  It finds that CLICK's windows by its pid. It finds its files in the folder that
  ``click_temp_dir`` returns for its main window. It never deletes a temp folder, because
  CLICK looks after its own.
- It never writes to the PLC. Every WM_COMMAND goes through ``Desktop.command``, which
  sends only the commands on its allowlist (click_desktop.py). The one mouse click it makes
  (``try --wire``) is posted to the ladder view, through ``Desktop.click_ladder``.
- It connects only when the Connect dialog scans the same LAN and its PLC list has read
  one PLC for ``PLC_SETTLE`` seconds. If the list shows two or more PLCs, the run stops.
  Once connected, the status bar must name a PLC within ``--timeout``. The result keeps it
  as ``plc``, and with ``--plc NAME`` it must be that PLC. If the bar cannot be read in that
  time, the connection stays unconfirmed and the run goes on. If ``--plc`` is given, the
  run stops instead.
- After a CLICK crashes, the PLC may still hold that CLICK's connection for a while. Connect
  may then show a box titled "CLICK Programming Software" that the Connect dialog owns. Its
  only text starts with the line ``CPU_TYPE_LINE`` ("CLICK Programming Software could not
  read the CPU type. ..."). Its one button is OK. The runner presses OK only in a box that
  matches all of these. It then waits until the Connect dialog is enabled, waits
  ``CPU_TYPE_WAIT`` seconds more and presses Connect again. It logs each press. If the box
  shows after the ``CPU_TYPE_TRIES``-th press too, the run stops with a reason that names the
  box. A box with that title and any other text or buttons stops the run, and the runner
  presses nothing in it.
- If a Scr*.tmp is in CLICK's temp folder before the paste (``scr_before_paste``) and the
  save does not rewrite it, the run stops. Otherwise the runner would decode it with the
  project.
- Each step waits for a condition. Waiting for a dialog gives up after ``--timeout``
  seconds (default 60). CLICK freezes while it pastes, so the paste, Syntax Check, save
  and close may take up to ``--paste-timeout`` (default 300). In a live run on 2026-11-15,
  a paste of 301 rungs froze CLICK for 16 s and their Syntax Check for 6 s. The paste
  is done when CLICK answers again and, if its status bar can be read, shows the rungs
  pasted. The final check is that the saved main program holds them. Nothing is sent to a
  CLICK that does not answer. A wait logs the status bar every ``STATUS_EVERY`` seconds.
- A CLICK error box (a dialog whose text is a code on a line of its own, then a message:
  "PTC-013", "Timeout on attempting to connect to PLC.") stops the run at any step. The
  code goes in ``click_error``, so a caller can decide to run again. Nothing is pressed in
  it. A box met while the cleanup disconnects after another stop is logged and kept as
  ``cleanup_click_error``. It is not what stopped the run. There is one exception. In
  ``try``, a box that an instruction dialog owns after its OK is the case's answer. A box
  there with no code, or with buttons other than one OK, is a question that the runner does
  not answer. The case is kept as ``other`` and the run stops. An import's answer is the
  "Import Database" box with one text and one OK, or the error list with one text and Ok.
  The export's answer is the "Export Database" box that reads "Completed!" and has one OK.
  Before it, Windows may ask whether to create the export's file, and the runner answers.
  Any other box there, or a second answer, stops the run.
- Any top-level window of CLICK that the step does not expect stops the run. Tooltips and
  drop shadows (``SysShadow`` with no title and no owner) do not, because they come and go
  over CLICK's windows at any step. The
  runner dumps every window into ``DIR/abort/`` (a window that does not answer is dumped
  without its edit text or a PNG). If CLICK answers with no dialog open, the runner
  disconnects it. It then ends CLICK without saving. A timeout, an error or Ctrl+C ends the
  run the same way. CLICK runs in a job that ends it when the runner's process ends,
  however that ends.

Login: CLICK fills in User Type itself (``admin``). The runner fills it in only when it is
empty, from ``--user-type`` or ``CLICK_RUNNER_USER_TYPE`` (default ``admin``). The password
comes from ``--password`` or ``CLICK_RUNNER_PASSWORD`` (default ``123click``). A PLC with
no password shows no Login dialog.
"""

from __future__ import annotations

import argparse
import codecs
import json
import os
import re
import shutil
import sys
import time
import warnings
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager, redirect_stdout
from dataclasses import KW_ONLY, asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import Any, NamedTuple

from click_desktop import (
    ADD_SUBROUTINE,
    ADDRESS_PICKER,
    CALL_DIALOG,
    COMPARE_DIALOG,
    CONTACT_NO_DIALOG,
    COPY_DIALOG,
    COUNTER_DIALOG,
    DELETE,
    DISCONNECT,
    DRUM_DIALOG,
    EDGE_DIALOG,
    EDIT_COPY,
    END_INSTRUCTION,
    EXPORT_NICKNAME,
    FOR_DIALOG,
    IMPORT_NICKNAME,
    IP_ADDRESS_CLASS,
    MATH_DIALOG,
    MDI_CLIENT_CLASS,
    NEW_PROJECT,
    OPEN_PROJECT,
    OUT_DIALOG,
    PASTE,
    READ_DATA_FROM_PLC,
    RECEIVE_DIALOG,
    RETURN_INSTRUCTION,
    SAVE_PROJECT_AS,
    SEARCH_DIALOG,
    SEND_DIALOG,
    SHIFT_DIALOG,
    SYNTAX_CHECK,
    SYSTEM_CONFIGURATION,
    TIMER_DIALOG,
    Control,
    Desktop,
    LadderViewError,
    Window,
)

DEFAULT_EXE = Path(r"C:\Program Files (x86)\AutomationDirect\CLICK Ver4.00\CLICK.exe")
DEFAULT_PASSWORD = "123click"
DEFAULT_USER_TYPE = "admin"
DEFAULT_TIMEOUT = 60.0
# The ceiling for the steps that CLICK may be busy in (paste, Syntax Check, save, close).
# CLICK freezes until a paste is done
DEFAULT_PASTE_TIMEOUT = 300.0
POLL_INTERVAL = 0.1
# How long one check waits for CLICK to answer (WM_NULL). A CLICK that does not answer in
# that time is busy, and that is not an error
IDLE_TIMEOUT = 2.0
# After a paste, CLICK answers on this many polls in a row before the paste is done
RESPONSIVE_POLLS = 3
# How often a wait logs the status bar (or that CLICK does not answer)
STATUS_EVERY = 10.0
# SYNTAX_REPOST_AFTER is how many seconds Output may stay empty, with CLICK idle, before
# Syntax Check is posted again. SYNTAX_POSTS is the most posts. CLICK ignores a Syntax Check
# posted soon after the last one's result showed. In one live run, CLICK ignored all 4
# checks posted 0 to 0.5 s after the result, and ran all 5 posted 1.5 s or more after it.
# CLICK shows nothing that says when it would accept one
SYNTAX_REPOST_AFTER = 2.0
SYNTAX_POSTS = 3
STATUS_BAR_ID = 59393  # AFX_IDW_STATUS_BAR
# The runner trusts the Connect dialog's PLC list once the list has read the same for this
# many seconds. The LAN scan adds its rows one at a time
PLC_SETTLE = 2.0
# An import is done once CLICK's main window is alone and its SC_.mdb has read the same for
# this many seconds. In the live runs, CLICK wrote SC_.mdb before its answer showed. The
# wait also catches a write that comes after the answer
IMPORT_SETTLE = 1.0
# How long a file dialog's File name edit must read the path set before it is pressed
# (``Run.fill_path``)
FILL_SETTLE = 1.0
# ``draw`` reads the cursor once the status bar's cursor pane has shown the same cell for this
# many seconds. In the live runs on 2026-12-05, the cursor pane showed the right cell 0.5 s
# after each key.
KEY_SETTLE = 0.5
# ``try`` writes each case's entry here as soon as it is known, one JSON line each
CASES_LOG = "cases.jsonl"
# A case that stopped this many runs before CLICK answered it is not tried again by --resume
MAX_STOPS = 2
# After CLICK crashes, the PLC may still hold the dead CLICK's connection. Connect then shows a
# box, about 30 s after the press, saying that CLICK could not read the CPU type. In the live
# runs on 2026-11-18, a Connect pressed about 9 s after a crash got the box, and one pressed
# about 47 s after a crash connected. The runner presses the box's OK, waits CPU_TYPE_WAIT
# seconds and presses Connect again, up to CPU_TYPE_TRIES presses in all. The second press then
# comes about 60 s after the crash, and the third about 110 s after it
CPU_TYPE_TRIES = 3
CPU_TYPE_WAIT = 20.0
# The first line of that box's text. The box has one OK button and no error code
CPU_TYPE_LINE = (
    "CLICK Programming Software could not read the CPU type. Please check these 3 possible causes:"
)
# What ``choose`` returns for a list not open for entry
_CLOSED = "closed"
# The runner presses an option button up to this many times, and gives each press this many
# seconds to show the state asked for. In a live run on 2026-11-17, the runner set Copy's
# address fields by WM_SETTEXT and then posted BM_CLICK to Termination Code. The first
# BM_CLICK left the button unchecked. The next BM_CLICK checked it
OPTION_PRESSES = 3
OPTION_WAIT = 3.0
# After OK in an instruction dialog, CLICK may show several error boxes in a row, each after
# the last one's OK. In a live run on 2026-11-16, a Pack of T1..T33 into DS1 showed OBJ-041 and
# then OBJ-024. The runner takes up to MAX_BOXES boxes for one OK. In another live run, a box
# stayed open for 60 s after its OK was pressed. So if a box is still open REPRESS_AFTER
# seconds after its OK, the runner presses OK once more
MAX_BOXES = 5
REPRESS_AFTER = 10.0
# How long the runner keeps trying to put data on the clipboard or to empty it while another
# program holds it open. In a live run on 2026-11-18, ClickNick's clipboard code gave up after
# its 20 tries in 1 s, twice, and the run stopped. No run has shown how long another program
# holds the clipboard. The runner waits 30 s. That is a guess. It is about the time of four
# cases under --wire --keep in that run
CLIPBOARD_WAIT = 30.0
# try --wire: rung 1's number in the ladder view, as a client point at CLICK v4.00's default
# zoom. A click posted there selects the rung and moves the cursor to 1:1:A. Edit > Delete
# then removes the whole rung. A live run on 2026-11-17 showed this
RUNG1_POINT = (25, 70)
RUNG1_CURSOR = "1:1:A"
# The contact that an output instruction is wired behind, and the coil that a contact
# instruction drives. After the contact's OK the cursor is at 1:1:B, and CLICK places an
# output instruction at column AF
WIRE_CONTACT = "X001"
WIRE_COIL = "Y001"
CONTACT_CURSOR = "1:1:B"

EXIT_OK = 0
EXIT_ABORTED = 1
EXIT_REFUSED = 2

# Live runs on 2026-11-20 showed the main window of CLICK 3.92 titled "CLICK Programming
# Software (Version3.92) - ...", and that of CLICK 3.43 "... (Version 3.43) - ...", with a space
_MAIN_TITLE = re.compile(r"^CLICK Programming Software \(Version ?[234]\.\d+\) - ")
_NOT_RESPONDING = " (Not Responding)"
_CURSOR = re.compile(r"\b(\d+):(\d+):([A-Z]+)\b")
_STEPS = re.compile(r"\b(\d+)/(\d+)\b")
# The text of a CLICK error box: a code, then the message ("PTC-013\nTimeout on ...")
_CLICK_ERROR = re.compile(r"^([A-Z]{2,}-\d{2,})\s*[\r\n]+\s*(\S.*)$", re.DOTALL)
# A Syntax Check line's code: "Main Program : Rung 2 : error C0201: No unconditional END ..."
_SYNTAX_CODE = re.compile(r"\b(?:error|warning) ([A-Z]\d{4}):")
# The rung CLICK names for the missing END: rung 1 in an empty main program, rung 2 once an
# instruction sits in rung 1
_END_RUNG = re.compile(r"\bRung (\d+) : error C0201:")
# The status bar's pane naming the PLC connected to, "192.168.1.241(Conformance)"
_PLC_PANE = re.compile(r"^\d+\.\d+\.\d+\.\d+\(.+\)$")
# The classes of the windows that may show over CLICK's windows at any step, with what each
# window is. A tooltip shows over a toolbar. A drop shadow lies under a menu. In three live
# runs on 2026-11-18, a shadow with no title and no owner showed while the runner filled the
# File name of Save As. The runner lists windows by process (``Desktop.windows``), and those
# runs listed the shadow among the windows of CLICK's process. The runner lets a shadow be
# only if it has no title and no owner, as in those runs (``_ignored_as``)
TOOLTIP_CLASS = "tooltips_class32"
SHADOW_CLASS = "SysShadow"
_IGNORED_CLASSES = {TOOLTIP_CLASS: "a tooltip", SHADOW_CLASS: "a drop shadow"}


def _ignored_as(window: Window) -> str | None:
    """Return what *window* is if the runner lets it be (``_IGNORED_CLASSES``), else None."""
    if window.cls == SHADOW_CLASS and (window.title or window.owner):
        return None
    return _IGNORED_CLASSES.get(window.cls)


class Refused(Exception):
    """Raised when the run must not start."""


class Aborted(Exception):
    """Raised to stop the run. The cleanup then ends CLICK."""


class ClickErrorBox(Aborted):
    """Raised when CLICK shows an error box, with the box's code (``PTC-013``) and message."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"CLICK error {code}: {message}")
        self.code = code


class ClickExited(Aborted):
    """Raised when CLICK exits during a wait that does not expect it to exit."""


class CaseCrashed(Aborted):
    """Raised when CLICK exits after OK in an instruction dialog, before it answers the case."""


class _Unconfirmed(Exception):
    """Raised when the status bar cannot be read during the wait to confirm the connection."""


# ---------------------------------------------------------------------------
# The windows each step expects
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Expect:
    """A top-level window of CLICK a step may see: its class, title and owner."""

    name: str
    cls: str
    title: str | None  # None matches any title
    owner: str  # The name of the expected window that owns it


# The runner tells the main frame apart by its title (_MAIN_TITLE) and by its having no
# owner. Its Afx class name holds a hash that changes, so the class cannot identify it.
MAIN = "main"
GUIDE = Expect("guide", "#32770", "What\u2019s New Feature Guide", MAIN)
STARTUP = Expect("startup", "TfrmStartup", "Startup", MAIN)
CONNECT = Expect("connect", "#32770", "Connect to CLICK PLC", "startup")
LOGIN = Expect("login", "#32770", "Login", "connect")
READ_PROMPT = Expect("read_prompt", "#32770", "Connect", "connect")
# The box that Connect may show when the PLC still holds a crashed CLICK's connection
# (CPU_TYPE_LINE). Only its text tells it apart from other boxes with this title
CPU_TYPE_BOX = Expect("cpu_type_box", "#32770", "CLICK Programming Software", "connect")
# What the runner waits for after it presses Connect. A reason that stops the run names it
CONNECT_ANSWER = "Login or the read-project question"
SAVE_AS = Expect("save_as", "#32770", "Save As", MAIN)
DISCONNECT_PROMPT = Expect("disconnect_prompt", "#32770", "CLICK Programming Software", MAIN)
# File > Import > Nickname, as live runs on 2026-11-15 dumped it. It opens an Open dialog
# whose template adds three import modes (Delphi radio buttons, Merge (Project priority)
# checked as it opens). Then a progress window shows. While the progress window is still up,
# one answer shows: a box reading "Completed!" or the error list. The progress window's
# title is its Delphi form's name at first, then the mode
IMPORT_MODE = "Delete Existing"
OPEN = Expect("open", "#32770", "Open", MAIN)
IMPORT_STARTING = Expect("import_starting", "TfrmProgress", "frmProgress", MAIN)
IMPORT_PROGRESS = Expect("import_progress", "TfrmProgress", f"Import - {IMPORT_MODE}", MAIN)
IMPORT_DONE = Expect("import_done", "#32770", "Import Database", MAIN)
IMPORT_ERRORS = Expect("import_errors", "TfrmErrorList", "Import Error List", MAIN)
# File > Export > Nickname. TagDB.dll handles both Import and Export. Two live runs on
# 2026-11-18 dumped the export's windows:
# - The Save As: confirmed by a live run on 2026-11-18. It is a #32770 titled "Save As" and
#   owned by the main window. The runner filled its File name edit (Edit 1148 in ComboBox
#   1148), as in the project's Save As.
# - The "Export Database" box: confirmed by a live run on 2026-11-18. It reads "Completed!"
#   (``EXPORT_COMPLETED``) beside an icon with no text, and has one OK (id 2). The runner takes
#   the box only if it reads ``EXPORT_COMPLETED`` and has one OK button. TagDB.dll also holds
#   the title "Export Error". A box with that title stops the run.
# - Windows' question whether to create the file: possible, but neither live run saw it.
#   TagDB.dll's three save dialogs set ofCreatePrompt, and the runner saves to a file that does
#   not exist. So Windows may ask, in a box owned by the Save As. The box's title and words
#   would depend on Windows' language. The runner matches any title, and presses Yes only if
#   the file is still missing, a text in the box names the file, and the buttons are Yes and
#   No.
# - The progress window: neither live run saw it. The import's progress window is titled
#   "frmProgress", its Delphi form's name, at first. The runner lets the export's progress
#   window be only with that title. A progress window with any other title stops the run.
# Any other window stops the run
EXPORT_SAVE = Expect("export_save", "#32770", "Save As", MAIN)
EXPORT_CREATE = Expect("export_create", "#32770", None, EXPORT_SAVE.name)
EXPORT_STARTING = Expect("export_starting", "TfrmProgress", "frmProgress", MAIN)
EXPORT_DONE = Expect("export_done", "#32770", "Export Database", MAIN)
EXPORT_COMPLETED = "Completed!"
# The file that CLICK writes, under DIR, and the copy of it that the runner reads
EXPORT_WRITTEN = Path("click") / "nicknames.csv"
EXPORT_COPY = "export.csv"
# export-nicknames --reopen: the project that the runner saves and opens, and the folder
# of the second export. That folder holds its own EXPORT_WRITTEN and EXPORT_COPY.
EXPORT_SAVED = "saved.ckp"
EXPORT_REOPENED = "reopened"
# export-nicknames --open-first: the project that the runner saves and opens before the write
EXPORT_FIRST = "first.ckp"
# File > Open Project: while CLICK reads the project, it shows this progress box. A live
# run on 2026-11-16 found a progress bar, "Reading ..." and a hidden button in it. CLICK
# also leaves the project's name out of the main window's title
PROJECT_READING = Expect("project_reading", "#32770", "Project Reading", MAIN)
# PLC > Read Data from PLC, as a live run on 2026-11-16 dumped it: a Delphi form with a
# check box per memory type (DS, DD, DH and DF checked as it opens), All, Read, Close, Help
READ_DATA = Expect("read_data", "TfrmReadWriteDataMemory", "Read Data from PLC", MAIN)
# Its Read opens a Save dialog owned by the form, then a progress window (two bars and
# Cancel) while it reads
SAVE_DATA = Expect("save_data", "#32770", "Save", "read_data")
READING_DATA = Expect(
    "reading_data", "TfrmReadWriteDataMemoryStatus", "Data Memory Reading..", "read_data"
)
# Program > Address Picker, as a live run on 2026-11-16 dumped it: a Delphi form with a
# TStringGrid of every address (Address, Data Type, Nickname, Used, Initial Value, Retentive,
# Address Comment), the memory types as tabs, filters, OK, Cancel and Help
PICKER = Expect("picker", "TfrmTagDB", "Address Picker : Edit Mode", MAIN)
# System Configuration, and the notice it shows over itself the first time it opens in a
# CLICK. The notice has one OK button
SYSTEM_CONFIG = Expect("system_config", "TfrmSystemConfig", "System Configuration", MAIN)
SYSTEM_CONFIG_NOTICE = Expect(
    "system_config_notice",
    "TfrmInformationSystemConfigDlg",
    "System Configuration",
    "system_config",
)
# Startup's "Start a new project" opens CLICK's new-project wizard, as live runs on 2026-11-20
# dumped it. "Select a CPU Module" is a Delphi form that Startup owns. Its list box lists the CPUs
# (CPU_MODELS), with the first one selected. Above the list are a search field and a filter by
# series, which reads ALL as the form opens. A key sent to the list moves its selection, and the
# form then describes the CPU selected. After OK, CLICK closes the form and Startup. For some CPUs
# it first shows User Account Setup, which Startup owns. Live runs showed it for C0-11DD1E-D,
# C2-03CPU and C2-03CPU-2, and not for C0-02DD1-D. A new project's admin account has no password.
# So the OK of User Account Setup shows the error box GUI-153 ("admin password setting is
# required."). Its Cancel closes it, and the project keeps the CPU
NEW_CPU = Expect("new_cpu", "TfrmCPU", "Select a CPU Module", "startup")
USER_ACCOUNTS = Expect("user_accounts", "TfrmUserAccountsSetupDlg", "User Account Setup", "startup")
# The class of the buttons on User Account Setup (TNT Unicode controls for Delphi)
TNT_BUTTON = "TTntButton.UnicodeClass"
# File > New Project (NEW_PROJECT) while a project is open, as two live runs on 2026-11-21
# showed it. If the project has changes that were not saved, CLICK first asks "Save changes to
# <path>?" in a box that the main window owns, with the buttons Yes, No and Cancel. It asked
# nothing for a project saved since its last change. CLICK then deletes the project's files
# from its temp folder and titles the main window bare. It shows Startup, owned by the main
# window, and from there the same wizard as when CLICK starts. Once the CPU is picked, CLICK
# writes Project.ini and a new SC_.mdb in the same temp folder, and titles the main window
# "NewProject1.ckp". It wrote SC_.mdb again 1.6 s and 1.7 s after its first write, after the
# title had settled. The runner takes the project as made once SC_.mdb has been unchanged for
# NEW_SETTLE seconds. That value rests on those two runs, on one machine
SAVE_CHANGES = Expect("save_changes", "#32770", "CLICK Programming Software", MAIN)
_SAVE_CHANGES_TEXT = re.compile(r"^Save changes to (.+)\?$")
_SAVE_CHANGES_BUTTONS = [("&Yes", 6), ("&No", 7), ("Cancel", 2)]
NEW_SETTLE = 3.0
# The CPUs that the list in "Select a CPU Module" shows, in its order, as CLICK 4.00 lists them.
# Each is a model name in pyclickplc's module catalog. The catalog also has five CPUs that the
# list leaves out: C0-00DA-D, C0-00AA-D, C0-01DA-D, C0-01AA-D and C0-02DA-D
CPU_MODELS = (
    "C0-00DD1-D",
    "C0-00DD2-D",
    "C0-00DR-D",
    "C0-00AR-D",
    "C0-01DD1-D",
    "C0-01DD2-D",
    "C0-01DR-D",
    "C0-01AR-D",
    "C0-02DD1-D",
    "C0-02DD2-D",
    "C0-02DR-D",
    "C0-10DD1E-D",
    "C0-10DD2E-D",
    "C0-10DRE-D",
    "C0-10ARE-D",
    "C0-11DD1E-D",
    "C0-11DD2E-D",
    "C0-11DRE-D",
    "C0-11ARE-D",
    "C0-12DD1E-D",
    "C0-12DD2E-D",
    "C0-12DRE-D",
    "C0-12ARE-D",
    "C0-12DD1E-1-D",
    "C0-12DD2E-1-D",
    "C0-12DRE-1-D",
    "C0-12ARE-1-D",
    "C0-12DD1E-2-D",
    "C0-12DD2E-2-D",
    "C0-12DRE-2-D",
    "C0-12ARE-2-D",
    "C2-01CPU",
    "C2-02CPU",
    "C2-03CPU",
    "C2-01CPU-2",
    "C2-02CPU-2",
    "C2-03CPU-2",
)
# The value of ``new --cpu`` for a project with no CPU. Live runs on 2026-11-20 found that
# Cancel in Select a CPU Module shows Startup again, with the main window still disabled, on the
# project that CLICK opened as it started. The status bar reads "No select CPU". After a
# WM_CLOSE to Startup, the main window is alone and enabled. Its Save As writes a Project.ini
# with no [Sec21]
NO_CPU = "none"
# The instruction dialog ``try`` has open, and the error box it may own after OK
DIALOG = "dialog"
ANSWER_BOX = "answer_box"
# The classes of an instruction dialog's fields (Math's formula is a RichEdit, Send's Server
# IP Address an IP address control)
_FIELD_CLASSES = ("Edit", "RichEdit20W", IP_ADDRESS_CLASS)
# Four numbers of one to three digits, joined by dots. ``_ip_numbers`` also checks that each
# is at most 255
_IP_ADDRESS = re.compile(r"\A([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\Z")


# ---------------------------------------------------------------------------
# The instruction dialogs ``try`` fills, and its cases
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Instruction:
    """An instruction dialog: the ribbon command that opens it, its title, fields and modes.

    The control ids come from the dialog's template in CLICK's Inst_<name>.dll. A live run
    on 2026-11-15 found them in the open dialogs. A mode is a radio button. *opens_with*
    maps each button that no case sets to the state (BM_GETCHECK) that it showed when the
    dialog opened in a live run. ``try`` checks these states before it fills the dialog. A
    list is a drop-down list (a ComboBox) in which a case may pick an item.
    *opens_listing* gives the item that each list shows as the dialog opens, and ``try``
    checks that too. With *reads_every_field*, a case's answer has the text of every open
    field, as OK found it.

    *options* are the ids of the buttons (check boxes or radio buttons) that a case may set
    by the label they show or by id. ``try`` sets them once the fields are filled, because the
    fields decide which options show. With *mode_after_fields*, ``try`` presses the mode
    after the fields too, because the fields decide which modes are open (Compare's
    operators). Otherwise it presses the mode before them (Math empties its fields on a type
    click). *kind* is where the instruction sits in a rung: ``output`` (at AF, behind a
    contact with ``--wire``) or ``contact`` (at A, driving a coil with ``--wire``).
    *option_radios* are the options that are radio buttons. Pressing a radio button checks
    it. Only a press on its pair unchecks it, so the runner never presses a radio button to
    uncheck it. *flags* names some options by the name of laddercodec's flag (``retained``,
    ``oneshot``), and a case may name an option that way too.

    *read_only* are the fields that CLICK fills itself, such as a timer's current value. The
    runner never sets them. It reads each one back whenever it shows. A case may name one,
    and the case is then taken only if the field reads what the case names. *mode_fields*
    gives the fields whose control depends on the mode. For each mode it maps a field to its
    control there. A field that the case names and that the mode does not list has no
    control in that mode. *no_control* names the fields that a case may name but that no
    control holds, each with the reason. A case that names one is not taken.

    *wire_refusal* says why ``try --wire`` cannot place the instruction, such as an input
    besides the first. ``try --wire`` wires only the first input and places no Next. If
    *wire_refusal_flag* is set, the refusal applies only to a case that checks that flag.
    """

    command: int
    title: str
    fields: dict[str, int]  # A field's name -> its edit's control id
    modes: dict[str, int]  # A mode's name -> its radio button's id
    opens_with: dict[int, int]  # A button's id -> its state (1 checked, 0 not)
    lists: dict[str, int] = field(default_factory=dict)  # A list's name -> its ComboBox's id
    opens_listing: dict[int, str] = field(default_factory=dict)  # A ComboBox's id -> its item
    # Whether ``read_back`` (and ``limits``) holds every open field as OK is pressed,
    # including the ones that a case leaves as the dialog filled them
    reads_every_field: bool = False
    options: tuple[int, ...] = ()  # The ids of the option buttons a case may set
    mode_after_fields: bool = False
    kind: str = "output"  # OUTPUT or CONTACT
    option_radios: tuple[int, ...] = ()
    flags: dict[str, int] = field(default_factory=dict)  # A flag's name -> its option's id
    read_only: dict[str, int] = field(default_factory=dict)  # A field's name -> its edit's id
    # A mode's name -> the fields whose control depends on the mode, each with that control
    mode_fields: dict[str, dict[str, int]] = field(default_factory=dict)
    no_control: dict[str, str] = field(default_factory=dict)  # A field's name -> the reason
    wire_refusal: str = ""
    wire_refusal_flag: str = ""

    def option_ids(self, key: str) -> tuple[int, ...]:
        """Return the ids of the option buttons that a case's option *key* may name.

        An id or a flag's name names one button. A label may name any of the instruction's
        ``options``, because only the open dialog shows which button has the label.
        """
        if _is_id(key):
            return (int(key),)
        if key in self.flags:
            return (self.flags[key],)
        return self.options

    def refuses_wire(self, case: Case) -> bool:
        """Return whether ``try --wire`` cannot place *case* (``wire_refusal``).

        With ``wire_refusal_flag``, the case is refused if any option that it checks may
        name the flag's button. That includes an option that the case names by a label.
        """
        if not self.wire_refusal:
            return False
        if not self.wire_refusal_flag:
            return True
        button = self.flags[self.wire_refusal_flag]
        return any(
            state == 1 and button in self.option_ids(key) for key, state in case.options.items()
        )

    def fields_in(self, mode: str | None) -> dict[str, int]:
        """Return the fields that a case may set in *mode*, each with its control's id."""
        return {**self.fields, **self.mode_fields.get(mode or "", {})}

    def field_names(self) -> set[str]:
        """Return every field name that a case may give, in any mode."""
        names = set(self.fields) | set(self.read_only) | set(self.no_control)
        for fields in self.mode_fields.values():
            names |= set(fields)
        return names


OUTPUT = "output"
CONTACT = "contact"

INSTRUCTIONS = {
    # Result is an Edit, the formula a RichEdit20W. Picking Hex empties both. The formula
    # shows addresses: Address (2007) is checked, not Nickname (2008). One Shot (2005) is off
    "math": Instruction(
        MATH_DIALOG,
        "Math",
        {"result": 2001, "formula": 2006},
        {"decimal": 2003, "hex": 2004},
        {2005: 0, 2007: 1},
    ),
    # The "to" fields are the end of a range. Block and Pack take a source range. Unpack takes
    # a destination range. Block shows the destination's end, which CLICK works out itself.
    # Fill (5002) takes a value in Source and a destination range. A live run on 2026-11-18
    # picked it and found all three fields open, and the option radios disabled. One Shot
    # (5024) is off.
    # As the fields change, CLICK relabels the option radios 5019 and 5020 with one of these
    # pairs: "Copy Value"/"Copy Binary", "Real Numbering"/"Exponential Numbering", "Copy
    # Character Value"/"Copy ASCII Code Value", "Suppress zero"/"Do not suppress zero". 5036
    # and 5037 open hidden, reading "Suppress zero" and "Do not suppress zero". The
    # Termination code field (5023, "$00" as the dialog opens) is open only while Termination
    # Code (5021) is checked. Live runs on 2026-11-17 showed this
    "copy": Instruction(
        COPY_DIALOG,
        "Copy",
        {
            "source": 5006,
            "source_end": 5009,
            "destination": 5014,
            "destination_end": 5017,
            "termination_code": 5023,
        },
        {"single": 5000, "block": 5001, "pack": 5003, "unpack": 5004, "fill": 5002},
        {5024: 0},
        options=(5019, 5020, 5036, 5037, 5021, 5024),
        option_radios=(5019, 5020, 5036, 5037),
    ),
    # The output type Out/Toggle (5009) is picked; Immediate (5006), One Shot (5007) and
    # Toggle Output (5008) are off
    "out": Instruction(
        OUT_DIALOG,
        "Out",
        {"address": 5002, "address_end": 5003},
        {},
        {5009: 1, 5006: 0, 5007: 0, 5008: 0},
    ),
    # Receive, as live runs on 2026-11-16 dumped it from Inst_RD.dll's template.
    # It opens on CPU Port2, Function Code 01 and Modbus 984 Addressing. The conformance
    # PLC's project sets Port2's protocol to MODBUS (a serial master: Slave ID, then the
    # Modbus fields). Slave ID reads 1 and Number of Bits 1. CPU Port1 shows the Modbus TCP
    # fields (an IP address control the runner does not fill). The runner never presses its
    # COM Port Setup, which edits the project's port setup. Number of Bits is "Number of
    # Master Addresses" for Function Code 03 and 04. Slave ID and Number of Bits open filled
    # (``reads_every_field``), so what a case leaves there is in its answer
    "receive": Instruction(
        RECEIVE_DIALOG,
        "Receive",
        {
            "slave_id": 5014,
            "slave_address": 5015,
            "master_address": 5016,
            "count": 5017,
            "receiving": 5020,
            "success": 5023,
            "error": 5026,
            "exception": 5029,
        },
        {},
        {},
        lists={"port": 5000, "function": 5001, "addressing": 5002, "word_swap": 5003},
        opens_listing={
            5000: "CPU Port2",
            5001: "01 - Read Coil Status",
            5002: "Modbus 984 Addressing",
        },
        reads_every_field=True,
    ),
    # Compare and Search, as a live run on 2026-11-17 dumped them from Inst_Compare.dll's and
    # Inst_Search.dll's templates. Their operators are unlabelled radio buttons. That run
    # placed DS1 ? DS2 with each button and decoded the result, which showed the operator
    # that each id stands for. Compare opens on ==. With TXT1 in Data A only == and != stay
    # visible, so the runner presses Compare's operator after it fills the fields. Compare
    # is a contact, so ``try`` runs it only with --wire
    "compare": Instruction(
        COMPARE_DIALOG,
        "Compare (A with B)",
        {"a": 5002, "b": 5003},
        {"==": 5006, "!=": 5007, ">": 5008, "<": 5009, ">=": 5010, "<=": 5011},
        {5006: 1},
        mode_after_fields=True,
        kind=CONTACT,
    ),
    # Search opens on ==, with Continuous Search (5021) and One Shot (5022) off
    "search": Instruction(
        SEARCH_DIALOG,
        "Search",
        {"value": 5007, "start": 5010, "end": 5013, "result": 5016, "found": 5019},
        {"==": 5000, "!=": 5001, ">": 5002, "<": 5003, ">=": 5004, "<=": 5005},
        {5000: 1, 5021: 0, 5022: 0},
        options=(5021, 5022),
        mode_after_fields=True,
    ),
    # The dialogs below, as a live run on 2026-11-18 dumped them. Each name is the one that
    # laddercodec's editor grids give the field, list, mode or flag.
    #
    # A live run on 2026-11-16 showed that CLICK's Syntax Check reports C0202 (Missing line
    # connection) for a Counter or a Timer whose Reset input is unwired. ``try --wire`` wires
    # only the first input, so it refuses Counter and a retentive Timer. Shift Register and
    # Drum have a Reset input too, and For needs a Next. No live run has tried them under
    # --wire, so ``try --wire`` refuses them as well.
    #
    # Timer opens on ON Delay (5008) and ms, with "Current value will not be retained" (5010)
    # checked. Retentive is its radio pair 5011. OFF Delay (5009) disables both. When Timer
    # Number (5001) is set to T1, CLICK fills Current Value (5007, read-only) with TD1
    "timer": Instruction(
        TIMER_DIALOG,
        "Timer",
        {"done": 5001, "preset": 5004},
        {"on_delay": 5008, "off_delay": 5009},
        {5010: 1, 5011: 0},
        lists={"unit": 5006},
        opens_listing={5006: "ms"},
        options=(5011,),
        option_radios=(5011,),
        flags={"retained": 5011},
        read_only={"accumulator": 5007},
        wire_refusal="A retentive Timer has a Reset input.",
        wire_refusal_flag="retained",
    ),
    # Counter opens on Count Up (5009). When Counter Number (5001) is set to CT1, CLICK fills
    # Current Value (5006) with CTD1 and Completion Bit (5007) with CT1. Both are read-only.
    # laddercodec's Counter has no field for the Completion Bit, so the runner names it
    # ``completion_bit``
    "counter": Instruction(
        COUNTER_DIALOG,
        "Counter",
        {"done": 5001, "preset": 5004},
        {"count_up": 5009, "count_down": 5010, "count_up_down": 5011},
        {},
        read_only={"accumulator": 5006, "completion_bit": 5007},
        wire_refusal="Counter has a Reset input.",
    ),
    "shift": Instruction(
        SHIFT_DIALOG,
        "Shift Register",
        {"start_bit": 5002, "end_bit": 5003},
        {},
        {},
        wire_refusal="Shift Register has a Clock input and a Reset input.",
    ),
    # For's One Shot (5003) is a check box. It opens unchecked
    "for": Instruction(
        FOR_DIALOG,
        "For",
        {"count": 5001},
        {},
        {5003: 0},
        options=(5003,),
        flags={"oneshot": 5003},
        wire_refusal="For needs a Next after it.",
    ),
    # Drum opens on Time Base (5000) and ms. Number of Steps (5021) and Number of Outputs
    # (5022) are Edits with up-down controls, from 1 to 16, and both open reading 1. All 16
    # rows of outputs, durations and events stay open whatever the numbers. Output i is
    # 5043 + i. In Time Base a step's duration is 5094 + i. In Event Base the same Edit is the
    # step's event, and Unit and Elapsed Time (5010) are disabled. In Time and Event (5127) a
    # step's duration is 5130 + i and its event 5094 + i. Load New Step Number (5017) enables
    # its step's field (5019). The pattern of outputs is a grid control whose cells have no ids
    "drum": Instruction(
        DRUM_DIALOG,
        "Drum",
        {
            "num_steps": 5021,
            "num_outputs": 5022,
            "current_step": 5006,
            "accumulator": 5010,
            "completion_flag": 5014,
            "jump_step": 5019,
            **{f"outputs[{i}]": 5043 + i for i in range(16)},
        },
        {"time_drum": 5000, "event_drum": 5001, "time_event_drum": 5127},
        {5016: 0, 5017: 0},
        lists={"unit": 5003},
        opens_listing={5003: "ms"},
        options=(5016, 5017),
        flags={"jog_enabled": 5016, "jump_enabled": 5017},
        mode_fields={
            "time_drum": {f"presets[{i}]": 5094 + i for i in range(16)},
            "event_drum": {f"events[{i}]": 5094 + i for i in range(16)},
            "time_event_drum": {
                **{f"presets[{i}]": 5130 + i for i in range(16)},
                **{f"events[{i}]": 5094 + i for i in range(16)},
            },
        },
        no_control={
            f"pattern[{step}][{output}]": "the Drum dialog's pattern is a grid whose cells "
            "have no control ids, so the runner cannot set a cell"
            for step in range(16)
            for output in range(16)
        },
        wire_refusal="Drum has a Reset input.",
    ),
    # Send opens on CPU Port2, Function Code 05 and Modbus 984 Addressing, with Slave ID 0. A
    # pick in Com Port sets the Function Code to 06 again, so the runner picks the lists in
    # this entry's order. Number of Bits (5017) is disabled under Function Code 05 and 06.
    # Word Swap (5003) is enabled only under 16. CPU Port1 and WLAN Port show the Server IP
    # Address (5036, an IP address control) and the Server Port Number (5039, which opens at
    # 502). The runner never presses COM Port Setup (5013)
    "send": Instruction(
        SEND_DIALOG,
        "Send",
        {
            "slave_id": 5014,
            "slave_address": 5015,
            "master_address": 5016,
            "count": 5017,
            "sending": 5020,
            "success": 5023,
            "error": 5026,
            "exception": 5029,
            "ip": 5036,
            "server_port": 5039,
        },
        {},
        {},
        lists={"port": 5000, "function": 5001, "addressing": 5002, "word_swap": 5003},
        opens_listing={
            5000: "CPU Port2",
            5001: "05 - Write Single Coil",
            5002: "Modbus 984 Addressing",
        },
        reads_every_field=True,
    ),
}
# try --wire: the contact that an output instruction is placed behind, and the Out coil
# that a contact instruction drives. The contact's dialog comes from Inst_ContactNO.dll. A
# live run found its address edit (5001) and Immediate (5003), which is off and closed. The
# coil is placed through the same dialog as the case instruction ``out``
WIRE_CONTACT_DIALOG = Instruction(
    CONTACT_NO_DIALOG, "Contact Normally Open", {"address": 5001}, {}, {5003: 0}, kind=CONTACT
)
WIRE_COIL_DIALOG = INSTRUCTIONS["out"]


@dataclass(frozen=True)
class Case:
    """One instruction to try: the rule table's row, what is tried, what is entered.

    *name* is the case's id. It is unique in its file, and a resumed run matches answers by it.
    """

    row: str  # The rule table's row ("A9")
    name: str  # What this case tries ("SD1")
    instruction: str  # A key of INSTRUCTIONS
    mode: str | None
    fields: dict[str, str]
    choices: dict[str, str] = field(default_factory=dict)  # A list's name -> the item picked
    # An option button's label or id (a decimal string) -> its state (1 checked, 0 not)
    options: dict[str, int] = field(default_factory=dict)

    def asks(self) -> dict[str, Any]:
        """Return what the case asks, under the keys that its entry in ``cases`` uses."""
        return {
            "row": self.row,
            "case": self.name,
            "instruction": INSTRUCTIONS[self.instruction].title,
            "mode": self.mode,
            "fields": self.fields,
            "choices": self.choices,
            "options": self.options,
        }


class OptionSet(NamedTuple):
    """What ``Run.set_option`` did.

    ``button`` is the button that *key* named. It is None when no button shows that label,
    or when more than one visible button does. ``pressed`` says whether it was pressed.
    ``problem`` says why it cannot be set, or is None once it reads as asked.
    """

    button: Control | None
    pressed: bool
    problem: str | None


# The value to assume when an entry that an older runner wrote lacks a key that
# ``Case.asks`` returns. Older runners did not write ``options``
_ASKED_BEFORE = {"options": {}}


def _is_id(key: str) -> bool:
    """Return whether an ``options`` key names its button by id (a decimal string), not by label."""
    return key.isascii() and key.isdecimal()


def _ip_numbers(text: str) -> tuple[int, int, int, int] | None:
    """Return the four numbers of the IP address *text* ("192.168.1.10"), or None.

    Return None unless *text* is four numbers from 0 to 255, joined by dots. That is all
    that an IP address control takes.
    """
    match = _IP_ADDRESS.match(text)
    if match is None:
        return None
    first, second, third, fourth = (int(part) for part in match.groups())
    if any(number > 255 for number in (first, second, third, fourth)):
        return None
    return first, second, third, fourth


def load_cases(path: Path) -> tuple[list[Case], list[str]]:
    """Return the cases in *path* and the addresses whose nicknames to read.

    Raise ValueError if the file is malformed. The file is
    ``{"cases": [{"row", "case", "instruction", "mode", "fields"}, ...],
    "nicknames": ["SD21", ...]}``. ``mode`` is required where the dialog has modes, and
    rejected where it has none. ``fields`` names the dialog's fields, each with its text. An
    optional ``choices`` names the dialog's lists, each with the item to pick. An optional
    ``options`` names the dialog's option buttons, each with 1 (checked) or 0. It names a
    button by its id (a decimal string, one of the instruction's ``options``), by the name
    of its flag (one of the instruction's ``flags``) or by the label that it shows. A label
    is checked only against the open dialog, because CLICK relabels some buttons. ``case`` is
    the case's id and must be unique in the file.
    """
    from pyclickplc.addresses import parse_address

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise ValueError("expected an object with a list under 'cases'")
    cases: list[Case] = []
    numbers: dict[str, int] = {}
    for number, entry in enumerate(data["cases"], 1):
        where = f"case {number}"
        if not isinstance(entry, dict):
            raise ValueError(f"{where} is not an object")
        unknown = set(entry) - {
            "row",
            "case",
            "instruction",
            "mode",
            "fields",
            "choices",
            "options",
        }
        if unknown:
            raise ValueError(f"{where} has unknown keys: {', '.join(sorted(unknown))}")
        row, name = entry.get("row"), entry.get("case")
        if not isinstance(row, str) or not row or not isinstance(name, str) or not name:
            raise ValueError(f"{where} needs a 'row' and a 'case'")
        where = f"case {number} ({row} {name})"
        if name in numbers:
            raise ValueError(
                f"{where} has the same 'case' id as case {numbers[name]}. Give each case its own 'case'."
            )
        numbers[name] = number
        instruction = INSTRUCTIONS.get(entry.get("instruction"))  # pyright: ignore[reportArgumentType]
        if instruction is None:
            raise ValueError(f"{where}: 'instruction' is not one of {', '.join(INSTRUCTIONS)}")
        mode = entry.get("mode")
        if instruction.modes and mode not in instruction.modes:
            raise ValueError(f"{where}: 'mode' is not one of {', '.join(instruction.modes)}")
        if not instruction.modes and mode is not None:
            raise ValueError(f"{where}: {instruction.title} has no modes")
        fields = entry.get("fields")
        if (
            not isinstance(fields, dict)
            or not fields
            or not all(isinstance(v, str) for v in fields.values())
        ):
            raise ValueError(f"{where}: 'fields' must name at least one field, each with text")
        unknown = set(fields) - instruction.field_names()
        if unknown:
            listed = [*instruction.fields, *instruction.read_only]
            for more in instruction.mode_fields.values():
                listed += [key for key in more if key not in listed]
            raise ValueError(
                f"{where}: {instruction.title} has no field {', '.join(sorted(unknown))} "
                f"(its fields: {', '.join(listed)})"
            )
        choices = entry.get("choices", {})
        if not isinstance(choices, dict) or not all(
            isinstance(v, str) and v for v in choices.values()
        ):
            raise ValueError(f"{where}: 'choices' must name lists, each with an item")
        unknown = set(choices) - set(instruction.lists)
        if unknown:
            raise ValueError(
                f"{where}: {instruction.title} has no list {', '.join(sorted(unknown))}"
                + (f" (its lists: {', '.join(instruction.lists)})" if instruction.lists else "")
            )
        options = entry.get("options", {})
        if not isinstance(options, dict) or not all(
            isinstance(k, str) and k and type(v) is int and v in (0, 1) for k, v in options.items()
        ):
            raise ValueError(
                f"{where}: 'options' must name option buttons, each with 1 (checked) or 0"
            )
        if options and not instruction.options:
            raise ValueError(f"{where}: {instruction.title} has no option buttons")
        unknown = {k for k in options if _is_id(k) and int(k) not in instruction.options}
        if unknown:
            raise ValueError(
                f"{where}: {instruction.title} has no option button {', '.join(sorted(unknown))} "
                f"(its option buttons: {', '.join(map(str, instruction.options))})"
            )
        cases.append(
            Case(
                row,
                name,
                entry["instruction"],
                mode,
                dict(fields),
                dict(choices),
                dict(options),
            )
        )
    nicknames = data.get("nicknames", [])
    if not isinstance(nicknames, list) or not all(isinstance(a, str) for a in nicknames):
        raise ValueError("'nicknames' must be a list of addresses")
    for address in nicknames:
        parse_address(address)  # ValueError names the address
    return cases, nicknames


# ---------------------------------------------------------------------------
# ``draw``: the steps that build rungs in CLICK's ladder editor
# ---------------------------------------------------------------------------

# The ladder's columns, from left to right. A contact goes in A to AE, an output in AF
COLUMNS = (*"ABCDEFGHIJKLMNOPQRSTUVWXYZ", "AA", "AB", "AC", "AD", "AE", "AF")
_CELL = re.compile(r"\A([1-9][0-9]*):(0|[1-9][0-9]*):([A-Z]{1,2})\Z")
# The name that CLICK gives the main program, in its MDI child and in the main window's title
MAIN_PROGRAM = "Main Program"
# Program > Add New Subroutine Program, as a live run on 2026-11-23 dumped it: a #32770 with
# the name field (Edit 1019), OK (1) and Cancel (2)
NEW_SUBROUTINE = Expect("new_subroutine", "#32770", "New Subroutine Program", MAIN)
SUBROUTINE_NAME_ID = 1019
# The arrow key that ``draw`` sends with Ctrl for each direction of a wire. No live run has
# drawn a wire with Ctrl+Left, so ``draw`` does not offer it.
WIRES = {"up": "UP", "down": "DOWN", "right": "RIGHT"}


@dataclass(frozen=True)
class Cell:
    """A cell of the ladder, as the status bar's cursor pane shows it ("1:2:AF").

    Rows count from 1. The cursor stands on row 0 when it is below the last rung.
    """

    rung: int
    row: int
    column: str

    @classmethod
    def parse(cls, text: object) -> Cell | None:
        match = _CELL.match(text) if isinstance(text, str) else None
        if match is None or match.group(3) not in COLUMNS:
            return None
        return cls(int(match.group(1)), int(match.group(2)), match.group(3))

    @property
    def line(self) -> tuple[int, int]:
        """The rung and the row, which order the cells from top to bottom."""
        return (self.rung, self.row)

    @property
    def index(self) -> int:
        return COLUMNS.index(self.column)

    def __str__(self) -> str:
        return f"{self.rung}:{self.row}:{self.column}"


def _cell(text: str) -> Cell:
    """Return the cell *text* names. ``load_drawing`` has checked that it names one."""
    cell = Cell.parse(text)
    assert cell is not None, text
    return cell


@dataclass(frozen=True)
class Piece:
    """What a ``place`` step puts in the ladder, and how the runner puts it there.

    *command* is the ribbon button. *title* is the dialog that the button opens, or None
    when CLICK places the instruction at once. *fields* maps each field that the step gives
    to its edit's id. *mode* is the radio button that must be checked before OK. *lists*
    maps each list that the step gives to its ComboBox's id. *output* is True for an
    instruction that goes in column AF, and False for a contact.
    """

    command: int
    title: str | None
    fields: dict[str, int] = field(default_factory=dict)
    mode: int | None = None
    lists: dict[str, int] = field(default_factory=dict)
    output: bool = True

    def lands(self, before: Cell) -> Cell | None:
        """Return the cell where the cursor should be after this piece is placed at *before*.

        After an output, the cursor is in column AF of the same row. After a contact, it is
        one column to the right. Return None for a contact at AF, which has no column after it.
        """
        if self.output:
            return Cell(before.rung, before.row, "AF")
        if before.column == "AF":
            return None
        return Cell(before.rung, before.row, COLUMNS[before.index + 1])


# The live runs on 2026-12-05 found these ids in the Edge Contact and Call dialogs. The ids of
# Contact Normally Open, Out and Copy are those in ``INSTRUCTIONS``. Edge Contact opens with
# Rising Edge (1000) checked, and Falling Edge is 1001. Call's ComboBox lists the project's
# subroutines.
PIECES = {
    "contact": Piece(CONTACT_NO_DIALOG, "Contact Normally Open", {"address": 5001}, output=False),
    "rise": Piece(EDGE_DIALOG, "Edge Contact", {"address": 1003}, mode=1000, output=False),
    "fall": Piece(EDGE_DIALOG, "Edge Contact", {"address": 1003}, mode=1001, output=False),
    "out": Piece(OUT_DIALOG, "Out", {"address": 5002}),
    "copy": Piece(COPY_DIALOG, "Copy", {"source": 5006, "destination": 5014}),
    "call": Piece(CALL_DIALOG, "Call", lists={"subroutine": 5001}),
    "return": Piece(RETURN_INSTRUCTION, None),
    "end": Piece(END_INSTRUCTION, None),
}


@dataclass(frozen=True)
class Drawing:
    """The steps in ``draw``'s STEPS.json: each subroutine's steps, then the main program's."""

    subroutines: dict[str, list[dict[str, Any]]]
    main: list[dict[str, Any]]


def load_drawing(path: Path) -> Drawing:
    """Read ``draw``'s STEPS.json. Raise ValueError for a step that the runner cannot take."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("STEPS.json must be an object with 'main' and, if needed, 'subroutines'")
    unknown = sorted(set(data) - {"main", "subroutines"})
    if unknown:
        raise ValueError(f"STEPS.json has unknown keys: {', '.join(unknown)}")
    subroutines = data.get("subroutines", {})
    if not isinstance(subroutines, dict):
        raise ValueError("'subroutines' must map each subroutine's name to its steps")
    if any(not name.strip() for name in subroutines):
        raise ValueError("a subroutine needs a name")
    for program, steps in [*subroutines.items(), ("main", data.get("main"))]:
        if not isinstance(steps, list):
            raise ValueError(f"the steps of {program} must be a list")
        for number, step in enumerate(steps, 1):
            _check_step(f"{program} step {number}", step)
    return Drawing(dict(subroutines), data["main"])


def _check_step(what: str, step: object) -> None:
    """Raise ValueError unless *step* is an ``at``, a ``wire`` or a ``place`` step."""
    if not isinstance(step, dict):
        raise ValueError(f"{what}: a step must be an object")
    kinds = [kind for kind in ("at", "wire", "place") if kind in step]
    if len(kinds) != 1:
        raise ValueError(f"{what}: give one of at, wire, place")
    if "at" in step:
        allowed = {"at"}
        if Cell.parse(step["at"]) is None:
            raise ValueError(f"{what}: {step['at']!r} is not a cell")
    elif "wire" in step:
        allowed = {"wire", "to"}
        if not isinstance(step["wire"], str) or step["wire"] not in WIRES:
            raise ValueError(f"{what}: no wire {step['wire']!r}. Use one of {', '.join(WIRES)}.")
        if "to" not in step:
            raise ValueError(f"{what}: a wire needs 'to', the cell where the cursor must land")
        if Cell.parse(step["to"]) is None:
            raise ValueError(f"{what}: {step['to']!r} is not a cell")
    else:
        piece = PIECES.get(step["place"]) if isinstance(step["place"], str) else None
        if piece is None:
            raise ValueError(
                f"{what}: no instruction {step['place']!r}. Use one of {', '.join(PIECES)}."
            )
        place = step["place"]
        names = [*piece.fields, *piece.lists]
        missing = [name for name in names if name not in step]
        if missing:
            raise ValueError(f"{what}: {place} needs {', '.join(missing)}")
        extra = sorted(set(step) - {"place", *names})
        if extra:
            raise ValueError(f"{what}: {place} takes no {', '.join(extra)}")
        if not all(isinstance(step[name], str) for name in names):
            raise ValueError(f"{what}: each of {', '.join(names)} must be text")
        return
    extra = sorted(set(step) - allowed)
    if extra:
        raise ValueError(f"{what}: unknown keys: {', '.join(extra)}")


# ---------------------------------------------------------------------------
# ``import``: a nickname CSV, its rows, and CLICK's error list
# ---------------------------------------------------------------------------

# A line of an error list entry naming the file's line: "Line 14 : Address = DS25, ..."
_IMPORT_LINE = re.compile(r"^Line (\d+) : (.*)$", re.DOTALL)
_IMPORT_CAUSE = "Cause : "


def split_rows(data: bytes) -> tuple[bytes, list[tuple[int, bytes]]]:
    """Return the first line of the CSV *data* (its header) and each line after it with its number.

    CLICK reads a nickname CSV line by line. A line break inside a quoted cell ends the row
    there, and the error list names the rest as the next line. So each row is one line,
    with its line end. Lines are numbered from 1 for the header, as CLICK's error list
    numbers them. A line that is only a line end is not a row. The function keeps the
    bytes as they are and splits after each line feed byte. That works for an ASCII-compatible
    encoding (UTF-8, Latin-1, CP1252) and not for UTF-16. A file with CR line ends only is one
    line: a header and no rows.
    """
    *ended, last = data.split(b"\n")
    lines = [line + b"\n" for line in ended] + ([last] if last else [])
    if not lines:
        return b"", []
    header, *rows = lines
    return header, [(number, row) for number, row in enumerate(rows, 2) if row.strip(b"\r\n")]


def parse_import_errors(text: str) -> list[dict[str, Any]]:
    """Return the entries of CLICK's Import Error List, each with its error, line and cause.

    On 2026-11-15 a live run read entries made of lines such as "Error : Unable to import
    to Database.", "Line 19 : <the line as in the file>" and "Cause : The memory address is
    not supported by this CLICK CPU module.". An empty line followed each entry. The
    function keeps the text of the named line exactly, because a space at either end or a
    tab in it is often what the row was written to test. An empty line is not part of an
    entry. A line in no known form goes under ``other``. The function splits lines at CR LF
    or LF only. A vertical tab or form feed is text.
    """
    entries: list[dict[str, Any]] = []
    for block in re.split(r"\r?\n\r?\n", text):
        lines = [part for part in re.split(r"\r?\n", block) if part]
        if not lines:
            continue
        first, *rest = lines
        entry: dict[str, Any] = {"error": first, "line": None, "text": None, "cause": None}
        for part in rest:
            match = _IMPORT_LINE.match(part)
            if match and entry["line"] is None:
                entry.update(line=int(match.group(1)), text=match.group(2))
            elif part.startswith(_IMPORT_CAUSE) and entry["cause"] is None:
                entry["cause"] = part.removeprefix(_IMPORT_CAUSE)
            else:
                entry.setdefault("other", []).append(part)
        entries.append(entry)
    return entries


# ---------------------------------------------------------------------------
# ``export-nicknames``: the bytes of CLICK's nickname export
# ---------------------------------------------------------------------------

# The byte order marks that ``export_facts`` looks for. UTF-32 LE's mark starts with UTF-16
# LE's, so the UTF-32 marks come first
_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
# A line end: CR LF, or a CR or an LF on its own
_LINE_END = re.compile(rb"\r\n|\n|\r")
# How many lines of the export ``export_facts`` keeps as text
EXPORT_FIRST_LINES = 5


def _decoded(data: bytes, encoding: str) -> str | None:
    """Return *data* decoded strictly as *encoding*, or None if it does not decode."""
    try:
        return data.decode(encoding)
    except UnicodeDecodeError:
        return None


def _character(line: int, column: int, raw: bytes) -> dict[str, Any]:
    return {
        "line": line,
        "column": column,
        "bytes": raw.hex(" "),
        "utf8": _decoded(raw, "utf-8"),
        "cp1252": _decoded(raw, "cp1252"),
    }


def export_facts(data: bytes) -> dict[str, Any]:
    """Return the facts about the bytes *data* of a nickname export.

    The function guesses no encoding. It reads bytes, and it decodes no UTF-16 or UTF-32. In
    such a file, a CR LF counts as a CR and an LF, and the columns count the NUL bytes, so
    these facts mean little.
    ``bom`` names such a file only if the file starts with a byte order mark. The facts are
    these:

    - ``size``: the number of bytes.
    - ``bom``: the encoding whose byte order mark starts *data* (``utf-8``, ``utf-16-le``,
      ``utf-16-be``, ``utf-32-le``, ``utf-32-be``), or None.
    - ``utf8`` and ``cp1252``: whether *data* decodes strictly in each encoding. A UTF-8 BOM
      is valid UTF-8.
    - ``line_endings``: how many line ends of each kind *data* holds. The kinds are CR LF
      (``crlf``), an LF without a CR before it (``lf``) and a CR without an LF after it
      (``cr``).
    - ``line_ending``: the one kind that *data* holds. It is ``mixed`` if *data* holds more
      than one kind, and None if it holds no line end.
    - ``first_lines``: the first ``EXPORT_FIRST_LINES`` lines without their line ends,
      decoded as Latin-1. Latin-1 makes each byte one character, so no byte is lost. A BOM
      stays at the start of the first line.
    - ``non_ascii``: each character that is not ASCII, in the order of the file. If *data*
      is valid UTF-8, a character is one UTF-8 sequence. Otherwise each byte from 0x80 up is
      one character. Each entry gives the character's line, its column, its bytes in hex,
      and what its bytes decode to in UTF-8 and in CP1252 (None if they do not decode). The
      column counts bytes from 1 at the start of the line. A BOM is a character too.
    """
    ends = [match.group() for match in _LINE_END.finditer(data)]
    counts = {"crlf": ends.count(b"\r\n"), "lf": ends.count(b"\n"), "cr": ends.count(b"\r")}
    kinds = [kind for kind, count in counts.items() if count]
    lines = _LINE_END.split(data) if data else []
    if ends and data.endswith(ends[-1]):
        lines.pop()  # The empty text after the last line end is not a line
    utf8 = _decoded(data, "utf-8") is not None
    characters: list[dict[str, Any]] = []
    for number, line in enumerate(lines, 1):
        if utf8:
            # No byte of a UTF-8 sequence is CR or LF, so each line decodes on its own
            column = 1
            for char in line.decode("utf-8"):
                raw = char.encode("utf-8")
                if not char.isascii():
                    characters.append(_character(number, column, raw))
                column += len(raw)
        else:
            for column, byte in enumerate(line, 1):
                if byte >= 0x80:
                    characters.append(_character(number, column, bytes([byte])))
    return {
        "size": len(data),
        "bom": next((name for mark, name in _BOMS if data.startswith(mark)), None),
        "utf8": utf8,
        "cp1252": _decoded(data, "cp1252") is not None,
        "line_endings": counts,
        "line_ending": kinds[0] if len(kinds) == 1 else ("mixed" if kinds else None),
        "first_lines": [line.decode("latin-1") for line in lines[:EXPORT_FIRST_LINES]],
        "non_ascii": characters,
    }


# ---------------------------------------------------------------------------
# ``paste --add-end``: an end() rung after the CSV's rungs
# ---------------------------------------------------------------------------

# The rung that ``paste --add-end`` appends, in laddercodec's CSV form: a wire across columns A
# to AE, and end() in AF
END_ROW = "R," + "-," * 31 + "end()"


def ends_unconditionally(rungs: Sequence[Any]) -> bool:
    """Return True if the last of *rungs* (laddercodec's) is an unconditional end().

    That rung has one row, a wire (``-``) in every condition column and end() in AF.
    """
    from laddercodec import End

    if not rungs:
        return False
    last = rungs[-1]
    return (
        last.logical_rows == 1
        and all(cell == "-" for cell in last.conditions[0])
        and isinstance(last.instructions[0], End)
    )


def with_end(data: bytes) -> bytes:
    """Return the ladder CSV *data* with ``END_ROW`` added as its last line.

    The row ends with the line end of *data*'s first line, or with LF if *data* has no line
    end. If the last line of *data* has no line end, the function adds one before the row.
    """
    match = _LINE_END.search(data)
    end = match.group() if match else b"\n"
    if data and not data.endswith((b"\n", b"\r")):
        data += end
    return data + END_ROW.encode("ascii") + end


def _file_state(path: Path) -> tuple[int, int] | None:
    """Return *path*'s size and modification time, or None if it cannot be read."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_size, stat.st_mtime_ns


def _end_rung(text: str) -> int | None:
    """Return the rung that a Syntax Check's text names for the missing END (C0201), or None."""
    match = _END_RUNG.search(text)
    return int(match.group(1)) if match else None


def _unnamed(check: dict[str, Any]) -> str:
    """Return a Syntax Check's text with its project's name replaced by ``<project>``.

    The name is ``check_syntax``'s ``project``. Checks of projects saved under other names
    then compare equal.
    """
    name = re.escape(check["project"])
    return re.sub(rf"(?<!\w){name}(?!\w)", "<project>", check["text"])


def _is_main(window: Window) -> bool:
    return (
        window.owner == 0
        and window.cls.startswith("Afx:")
        and bool(_MAIN_TITLE.match(window.title))
    )


def _describe(window: Window) -> str:
    return f"{window.cls!r} {window.title!r} (hwnd {window.hwnd}, owner {window.owner})"


def classify(
    windows: list[Window], expected: list[Expect], *, main: int | None = None
) -> tuple[dict[str, Window], list[Window]]:
    """Match *windows* to the main frame and *expected*.

    Return (name -> window, windows matching none). Each expectation matches at most one
    window. That window must be owned by the window that its ``owner`` names. So a second
    Login, or a Login owned by the wrong dialog, is unexpected. With *main*, the window with
    that hwnd is the main frame whatever its title. While CLICK closes or reads a project,
    it leaves the project's name out of the main window's title, so ``_MAIN_TITLE`` does
    not match it.
    """
    found: dict[str, Window] = {}
    rest = list(windows)
    mains = [w for w in rest if _is_main(w)] or [w for w in rest if w.hwnd == main]
    if mains:
        found[MAIN] = mains[0]
        rest.remove(mains[0])
    progress = True
    while progress:
        progress = False
        for expect in expected:
            if expect.name in found or expect.owner not in found:
                continue
            owner = found[expect.owner].hwnd
            for window in rest:
                if (
                    window.cls == expect.cls
                    and expect.title in (None, window.title)
                    and window.owner == owner
                ):
                    found[expect.name] = window
                    rest.remove(window)
                    progress = True
                    break
    return found, rest


def click_error(window: Window, controls: list[Control]) -> tuple[str, str] | None:
    """Return the (code, message) of *window* if it is a CLICK error box, else None.

    A live run on 2026-11-15 met one during connect. It was a ``#32770`` titled "CLICK
    Programming Software" with an OK button (id 2) and a Static. The Static read "PTC-013"
    and, on the next line, "Timeout on attempting to connect to PLC.".
    """
    if window.cls != "#32770":
        return None
    for control in controls:
        match = _CLICK_ERROR.match(control.text) if control.cls == "Static" else None
        if match:
            return match.group(1), " ".join(match.group(2).split())
    return None


def cpu_type_ok(controls: list[Control]) -> Control | None:
    """Return the OK button of the box that says CLICK could not read the CPU type, or None.

    *controls* are those of a ``CPU_TYPE_BOX`` window. A live run on 2026-11-18 dumped the
    box. It had one Static whose text starts with ``CPU_TYPE_LINE`` on a line of its own, an
    empty Static for the icon, and one Button, OK (id 2). The function returns None if the
    window has a control of any other class, any other text or any other button, or if OK
    is hidden or disabled.
    """
    if any(c.cls not in ("Static", "Button") for c in controls):
        return None
    texts = [c.text for c in controls if c.cls == "Static" and c.text]
    buttons = [c for c in controls if c.cls == "Button"]
    if len(texts) != 1 or texts[0].splitlines()[0] != CPU_TYPE_LINE or len(buttons) != 1:
        return None
    ok = buttons[0]
    if ok.text != "OK" or ok.id != 2 or not (ok.visible and ok.enabled):
        return None
    return ok


def save_changes_no(controls: list[Control], project: str | None) -> Control | None:
    """Return the No button of CLICK's question whether to save *project*, or None.

    *controls* are those of a ``SAVE_CHANGES`` window. A live run on 2026-11-21 dumped the
    box. It had one Static that read "Save changes to <path>?", an empty Static for the icon,
    and the buttons &Yes (id 6), &No (id 7) and Cancel (id 2). The function returns None if
    the window has a control of any other class or any other button, if No is hidden or
    disabled, or if the path's file name is not *project*, compared without case.
    """
    if project is None or any(c.cls not in ("Static", "Button") for c in controls):
        return None
    texts = [c.text for c in controls if c.cls == "Static" and c.text]
    buttons = [(c.text, c.id) for c in controls if c.cls == "Button"]
    match = _SAVE_CHANGES_TEXT.match(texts[0]) if len(texts) == 1 else None
    if match is None or buttons != _SAVE_CHANGES_BUTTONS:
        return None
    if PureWindowsPath(match.group(1)).name.casefold() != project.casefold():
        return None
    no = next(c for c in controls if c.cls == "Button" and c.id == 7)
    return no if no.visible and no.enabled else None


def _child(
    controls: list[Control], *, cls: str, id: int, text: str | None = None
) -> Control | None:
    for control in controls:
        if control.cls == cls and control.id == id and (text is None or control.text == text):
            return control
    return None


# The keys ``picker --key`` takes by name
_VIRTUAL_KEYS = {
    "RETURN": 0x0D,
    "ESCAPE": 0x1B,
    "TAB": 0x09,
    "END": 0x23,
    "HOME": 0x24,
    "LEFT": 0x25,
    "UP": 0x26,
    "RIGHT": 0x27,
    "DOWN": 0x28,
    "F2": 0x71,
}


def _labelled(controls: list[Control], cls: str, text: str) -> Control | None:
    """Return the one *cls* control that reads *text*, or None if there is none or more than one.

    A Delphi form's controls have no ids of their own. The id of each one reads as its
    hwnd, so the runner finds them by their text.
    """
    found = [c for c in controls if c.cls == cls and c.text == text]
    return found[0] if len(found) == 1 else None


def _require(control: Control | None, what: str) -> Control:
    if control is None:
        raise Aborted(f"{what} not found")
    return control


@dataclass(frozen=True)
class StatusBar:
    """The panes of the main window's status bar.

    In a live run on 2026-11-15, the panes read as follows offline: "", "Bit", "Integer",
    "Integer(2 words)", "Floating point", "Hex", "Text", "Ascii", "-----", "0000/8000"
    (program steps), "No select CPU", "1:1:A" (cursor), five empty panes, "NUM", "". In
    another live run, connected, they read "RUN" in place of "-----", "C2-03CPU", and
    "192.168.1.241(Conformance)" three panes after the cursor. Once disconnected again,
    they read "Offline" and "No select CPU".
    """

    panes: tuple[str, ...]

    @property
    def rung(self) -> int | None:
        """Return the rung in the cursor pane ("2:1:A" is rung 2)."""
        match = _CURSOR.search("  ".join(self.panes))
        return int(match.group(1)) if match else None

    @property
    def cursor(self) -> str | None:
        """Return the cursor pane ("1:1:AF"), or None."""
        match = _CURSOR.search("  ".join(self.panes))
        return match.group(0) if match else None

    @property
    def steps(self) -> int | None:
        """Return the program steps used ("0004/8000" is 4)."""
        match = _STEPS.search("  ".join(self.panes))
        return int(match.group(1)) if match else None

    @property
    def plc(self) -> str | None:
        """Return the pane that names the PLC connected to ("192.168.1.241(Conformance)")."""
        return next((p.strip() for p in self.panes if _PLC_PANE.match(p.strip())), None)

    @property
    def plc_name(self) -> str | None:
        """Return the PLC's name from the ``plc`` pane ("Conformance")."""
        plc = self.plc
        return plc[plc.index("(") + 1 : -1] if plc else None

    def shows_paste(self, before: StatusBar, rungs: int) -> bool:
        """Return whether this reading, compared with *before* the paste, shows *rungs* pasted.

        A paste moves the cursor down by the rungs pasted, or raises the program steps. In
        a live run on 2026-11-15, the steps stayed at 0000/8000 after a paste of a rung with
        a contact and a coil. So the cursor is what shows a paste. A rise of the steps counts
        too.
        """
        if before.rung is not None and self.rung == before.rung + rungs:
            return True
        return before.steps is not None and self.steps is not None and self.steps > before.steps


def _json_default(value: object) -> object:
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"not JSON: {value!r}")


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


@dataclass
class Settings:
    # "paste", "record", "try", "import", "export-nicknames", "read-data", "reopen", "picker",
    # "new" or "draw"
    command: str
    out: Path
    # The rest are keyword-only. A field added among them then cannot shift a caller's
    # arguments
    _: KW_ONLY
    # paste's ladder CSV, import's nickname CSV, and the nickname CSV that export-nicknames
    # imports first (--import)
    csv: Path | None = None
    add_end: bool = False  # paste: append an end() rung unless the CSV ends with one
    each_row: bool = False  # import: each row on its own too
    cases: Path | None = None  # try's CASES.json
    steps: Path | None = None  # draw's STEPS.json
    keep: bool = False  # try: save each accepted case's project and decode it
    wire: bool = False  # try: wire each case into a rung of its own (contact, coil)
    resume: Path | None = None  # try: the run whose answers to carry (its DIR)
    stop_after: int | None = None  # try: stop cleanly once this many cases were tried
    # export-nicknames: the script that writes into CLICK's SC_.mdb before the export (--write)
    write: Path | None = None
    # export-nicknames: save, open the save and export again (--reopen)
    reopen_export: bool = False
    # export-nicknames: save and open the save before the write (--open-first)
    open_first: bool = False
    # export-nicknames and picker: close Startup and never connect (--offline)
    offline: bool = False
    ini_add: str | None = None  # reopen: lines added to the end of the project's Project.ini
    keys: tuple[str, ...] = ()  # picker: keys sent to the Address Picker's grid or editor
    ok: bool = False  # picker: close the Address Picker by OK
    # picker: close the Address Picker by Cancel. With neither ok nor cancel, WM_CLOSE closes it
    cancel: bool = False
    cpu: str | None = None  # new and draw: the CPU model to pick (CPU_MODELS), or NO_CPU
    exe: Path = DEFAULT_EXE
    password: str = DEFAULT_PASSWORD
    user_type: str = DEFAULT_USER_TYPE
    timeout: float = DEFAULT_TIMEOUT
    paste_timeout: float = DEFAULT_PASTE_TIMEOUT
    plc: str | None = None  # The PLC's name the status bar must show once connected
    poll: float = POLL_INTERVAL
    record: bool = False


def _prepare(csv: Path, mdb: Path | None):
    """Encode *csv* for the clipboard. With *mdb*, first add its addresses to that SC_.mdb."""
    from clicknick.ladder.program import prepare_csv_load

    return prepare_csv_load(csv, click_v4=True, mdb_path=mdb)


def _decode(click_dir: Path, csv_dir: Path):
    from clicknick.ladder.program import program_save

    return program_save(click_dir, csv_dir)


class ClipCsv(NamedTuple):
    """What ``_decode_clip`` made of a clipboard.

    ``written`` says whether it wrote the CSV. ``unreadable`` names what in the clipboard
    laddercodec cannot read or write. It is None when laddercodec can read and write all of
    it.
    """

    written: bool
    unreadable: str | None


def _decode_clip(clip: Path, csv: Path) -> ClipCsv:
    """Decode the CLICK clipboard data in *clip* into the ladder CSV *csv*.

    The function decodes with laddercodec's ``decode`` and writes with its ``write_csv``,
    the way ``program_save`` writes main.csv. If ``decode`` raises on data that it cannot
    decode at all, this function raises too. The parts of the data that it decodes but
    cannot read are listed in ``unreadable``. Each part is labelled with who found it and
    how that finder numbers rungs:

    - Before the CSV is written, ClickNick's ``_unreadable_instructions`` names each
      instruction that laddercodec cannot read, as ``program_save`` does. These parts start
      with ``ClickNick, rungs from 1``.
    - Each warning issued while decoding or writing, whose category laddercodec defines, is
      listed with laddercodec's message. These parts start with ``laddercodec <warning>,
      rungs from 0``, where <warning> is the category's name.

    A plain ``UserWarning`` from laddercodec (such as the writer's warning about lost
    trailing blank rows) is not listed. The function issues it again as it would have been
    shown. For a rung that holds an instruction it cannot read, ``write_csv`` writes a marker
    rung and issues an ``UndecodedRungWarning``. For a rung that it cannot write at all, it
    raises ``CsvWriteError``. Then no CSV is kept, and the list ends with the reason
    (``laddercodec: the CSV cannot be written``).
    """
    from laddercodec import CsvWriteError, decode, write_csv

    from clicknick.ladder.program import _unreadable_detail, _unreadable_instructions

    found: list[str] = []
    refused: str | None = None  # Why write_csv refused, if it did
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        rungs = decode(clip.read_bytes())
        found.extend(
            f"ClickNick, rungs from 1: rung {number}, {name}: {_unreadable_detail(name)}"
            for number, rung in enumerate(rungs, start=1)
            for name in _unreadable_instructions(rung)
        )
        try:
            write_csv(csv, rungs)
        except CsvWriteError as exc:
            csv.unlink(missing_ok=True)  # Remove what was written before it raised
            refused = f"laddercodec: the CSV cannot be written: {type(exc).__name__}: {exc}"
    for warning in caught:
        category = warning.category
        if category.__module__.split(".")[0] == "laddercodec":
            found.append(f"laddercodec {category.__name__}, rungs from 0: {warning.message}")
        else:  # Not about the clipboard: show it as it would have been shown
            warnings.warn_explicit(warning.message, category, warning.filename, warning.lineno)
    if refused is not None:
        found.append(refused)
    return ClipCsv(refused is None, "; ".join(found) or None)


def _read_nicknames(mdb: Path, addresses: list[str]) -> dict[str, str | None]:
    """Return the nickname of each of *addresses* in the SC_.mdb at *mdb*, or None if no row."""
    from pyclickplc.addresses import get_addr_key, parse_address

    from clicknick.utils.mdb_operations import MdbConnection, load_all_addresses

    with MdbConnection(str(mdb)) as connection:
        rows = load_all_addresses(connection)
    found: dict[str, str | None] = {}
    for address in addresses:
        row = rows.get(get_addr_key(*parse_address(address)))
        found[address] = None if row is None else row.nickname
    return found


_ROW_COLUMNS = ("DataType", "Nickname", "InitialValue", "Retentive", "Comment", "Use")


def _rows_by_address(rows: Iterable[Sequence[Any]]) -> dict[str, dict[str, Any]]:
    """Return the address table's *rows* keyed by their address as CLICK shows it ("DS31").

    Each of the *rows* holds ``AddrKey``, ``MemoryType``, ``Address``, then ``_ROW_COLUMNS``.
    The result keeps the order given. Each row maps every column to its value as stored,
    including the first three. Two rows for one address raise RuntimeError, because a reading
    by address would hide one of them.
    """
    from pyclickplc.addresses import format_address_display

    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        key, memory_type, address, *values = row
        shown = format_address_display(str(memory_type).strip(), int(address))
        if shown in found:
            raise RuntimeError(
                f"two rows for {shown}: AddrKey {found[shown]['AddrKey']!r} and {key!r}"
            )
        found[shown] = {
            "AddrKey": key,
            "MemoryType": memory_type,
            "Address": address,
            **dict(zip(_ROW_COLUMNS, values, strict=True)),
        }
    return found


def _read_rows(mdb: Path) -> dict[str, dict[str, Any]]:
    """Return every row of the address table in the SC_.mdb at *mdb*, as stored, by address.

    It reads through Access ODBC only, so a NULL stays None and a text keeps every
    character. See ``_rows_by_address`` for what each row holds.
    """
    import pyodbc

    from clicknick.utils.mdb_shared import create_access_connection

    connection = create_access_connection(mdb)
    if not isinstance(connection, pyodbc.Connection):
        connection.close()
        raise RuntimeError(
            "reading SC_.mdb exactly as stored needs a Microsoft Access ODBC driver, and "
            "ClickNick could open it only through Windows Jet. Install the driver for this "
            "Python and run again."
        )
    try:
        cursor = connection.cursor()
        cursor.execute(
            f"SELECT AddrKey, MemoryType, Address, {', '.join(_ROW_COLUMNS)} "
            "FROM address ORDER BY AddrKey"
        )
        rows = cursor.fetchall()
    finally:
        connection.close()
    return _rows_by_address(rows)


def _write_mdb(script: Path, mdb: Path) -> dict[str, Any]:
    """Run *script* as ``python SCRIPT MDB`` with this Python, and return what it answered.

    The answer holds the exit code (``returncode``) and the text of ``stdout`` and
    ``stderr``. The script gets no stdin. It must finish within ``DEFAULT_PASTE_TIMEOUT``.
    """
    import subprocess

    done = subprocess.run(
        [sys.executable, str(script), str(mdb)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=DEFAULT_PASTE_TIMEOUT,
        check=False,
    )
    return {"returncode": done.returncode, "stdout": done.stdout, "stderr": done.stderr}


def _read_stored(scr: Path) -> dict[str, Any]:
    """Return the instructions in the Scr*.tmp at *scr* with the tags CLICK stored for them.

    Each rung is a list of its instructions. Each instruction has ``row`` (from 0),
    ``column``, ``class`` and ``type``. Under ``tags`` it has every scalar tag, keyed by
    its id in hex. A flag's value is ``""``. Under ``indexed`` it has the indexed tags that
    are not empty. ``error`` is laddercodec's framing error, or None. This function uses
    laddercodec's own walk of the file. The walk is private, but no public reader keeps the
    tags as stored. If laddercodec changes the walk, this function fails. The run itself
    does not fail.
    """
    from laddercodec.decode_program import _parse_header, _walk_until_framing_error

    data = scr.read_bytes()
    header = _parse_header(data)
    records, error = _walk_until_framing_error(data, header)
    rungs = []
    for record in records:
        rung = []
        for row, column, name, type_code, tags, _, numbers, texts, _ in record.instructions:
            indexed: dict[str, dict[str, object]] = {}
            for tag, entries in [*numbers.items(), *texts.items()]:
                filled = {str(index): value for index, value in entries.items() if value}
                if filled:
                    indexed[f"0x{tag:04X}"] = filled
            rung.append(
                {
                    "row": row,
                    "column": column,
                    "class": name,
                    "type": type_code,
                    "tags": {f"0x{tag:04X}": value for tag, value in tags.items()},
                    "indexed": indexed,
                }
            )
        rungs.append(rung)
    return {"program": header.name, "prog_idx": header.prog_idx, "rungs": rungs, "error": error}


@dataclass(frozen=True)
class NewProject:
    """The project that ``new`` saved, in the CLICK that has it open."""

    model: str | None  # The CPU picked, or None for a project with no CPU
    ckp: Path  # The project file that CLICK saved
    pid: int  # CLICK's process
    main: int  # CLICK's main window
    temp: Path  # CLICK's temp folder for the project (``click_temp_dir``)


def _ini_section(data: bytes, name: str) -> str | None:
    """Return the lines of the section [*name*] in the Project.ini *data*, or None if it has none.

    The text is decoded as Latin-1, so every byte is kept. It starts with the section's header
    and keeps the line ends. A line ends at LF.
    """
    lines = data.decode("latin-1").split("\n")
    header = f"[{name}]"
    for start, line in enumerate(lines):
        if line.removesuffix("\r") == header:
            end = start + 1
            while end < len(lines) and not lines[end].startswith("["):
                end += 1
            return "\n".join(lines[start:end]) + ("\n" if end < len(lines) else "")
    return None


class Run:
    """One run of the runner against one CLICK it starts.

    With *on_new_project*, ``new`` calls it with the run and the ``NewProject`` once CLICK has
    saved the project. CLICK still has the project open. The run then terminates CLICK instead
    of closing it. If the call changed the project, closing could show a save prompt. CLICK's
    temp folder then stays. If the call raises, the run stops as it does at any step.
    """

    def __init__(
        self,
        desktop: Desktop,
        settings: Settings,
        *,
        prepare: Callable[[Path, Path | None], Any] = _prepare,
        decode: Callable[[Path, Path], Any] = _decode,
        decode_clip: Callable[[Path, Path], ClipCsv] = _decode_clip,
        read_nicknames: Callable[[Path, list[str]], dict[str, str | None]] = _read_nicknames,
        read_rows: Callable[[Path], dict[str, dict[str, Any]]] = _read_rows,
        read_stored: Callable[[Path], dict[str, Any]] = _read_stored,
        write_mdb: Callable[[Path, Path], dict[str, Any]] = _write_mdb,
        on_new_project: Callable[[Run, NewProject], None] | None = None,
        stderr: Any = None,
    ) -> None:
        self.desktop = desktop
        self.s = settings
        self.prepare = prepare
        self.decode = decode
        self.decode_clip = decode_clip
        self.read_nicknames = read_nicknames
        self.read_rows = read_rows
        self.read_stored = read_stored
        self.write_mdb = write_mdb
        self.on_new_project = on_new_project
        self.cases: list[Case] = []
        self.drawing: Drawing | None = None  # draw's steps
        self.nickname_addresses: list[str] = []
        # These three serve try --resume and are keyed by case id. ``carried`` holds the
        # entries carried over from the earlier run. ``earlier_stops`` holds the stops of each
        # case that is tried again, and ``retried`` holds that case's last entry
        self.carried: dict[str, dict[str, Any]] = {}
        self.earlier_stops: dict[str, list[dict[str, Any]]] = {}
        self.retried: dict[str, dict[str, Any]] = {}
        # The ladder CSV that paste pastes. With --add-end it is DIR/pasted.csv
        self.paste_csv = settings.csv
        # import's CSV: its header and each row with the line it starts on
        self.header = b""
        self.rows: list[tuple[int, bytes]] = []
        self.stderr = sys.stderr if stderr is None else stderr
        self.started = time.monotonic()
        self.pid: int | None = None
        self.main: int | None = None
        self.connected = False
        self.log_path: Path | None = None
        self._dump_count = 0
        # The windows that were open before the main frame first appeared. ``starting``
        # lists those of them that are still open
        self._tolerated: set[int] = set()
        self._ignored: set[int] = set()  # The tooltips and drop shadows logged
        self._status_errors: set[str] = set()
        # CLICK's Scr*.tmp files before the paste (a new project has none)
        self._scr_before: tuple[tuple[str, int, int], ...] = ()
        self.starting: list[Window] = []
        self.result: dict[str, Any] = {
            "command": settings.command,
            "status": None,
            "step": None,
            "reason": None,
            "csv": settings.csv,
            "out": settings.out,
            "started": datetime.now(UTC).isoformat(timespec="seconds"),
            "elapsed": None,
            "timings": {},
            "syntax_check": None,
            "rungs": None,
            "plc": None,
            "click_error": None,
            "cleanup_click_error": None,
            "status_bar": {},
            "files": {},
            "click": {"exe": settings.exe, "pid": None, "main_hwnd": None, "closed": None},
        }
        if settings.command == "try":
            self.result.update(
                cases_file=settings.cases,
                keep=settings.keep,
                wire=settings.wire,
                resumed_from=settings.resume,
                carried=0,
                stop_after=settings.stop_after,
                stopped_after=None,
                stopped_at=None,
                left=None,
                crashed=[],
                nicknames=None,
                baseline_syntax_check=None,
                cases=[],
            )
        if settings.command == "paste" and settings.add_end:
            self.result.update(added_end=None)
        if settings.command == "import":
            self.result.update(import_mode=IMPORT_MODE, each_row=settings.each_row, imports=[])
        if settings.command == "export-nicknames":
            if settings.csv is not None:
                self.result.update(import_mode=IMPORT_MODE, imports=[])
            self.result.update(export=None)
            if settings.write is not None:
                self.result.update(write=None)
            if settings.reopen_export:
                self.result.update(export_reopened=None)
            if settings.write is not None or settings.reopen_export or settings.open_first:
                self.result.update(mdb_copies={})
        if settings.command == "reopen":
            self.result.update(ini_add=settings.ini_add, points={})
        if settings.command == "read-data":
            self.result.update(reading_seen=False)
        if settings.command == "picker":
            self.result.update(mdb_copies={}, keys=[], close=None)
        if settings.command in ("new", "draw"):
            cpu = None if settings.cpu == NO_CPU else settings.cpu
            self.result.update(cpu=cpu, cpu_list=None, user_accounts=None, project=None)
        if settings.command == "draw":
            self.result.update(steps=[], refused=None, drawn=None)

    # -- logging, timing, dumps ---------------------------------------------

    def log(self, message: str) -> None:
        line = f"{time.monotonic() - self.started:8.2f}  {message}"
        if self.log_path is not None:
            with self.log_path.open("a", encoding="utf-8") as file:
                file.write(line + "\n")
        print(line, file=self.stderr, flush=True)

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        self.result["step"] = name
        self.log(f"step {name}")
        began = time.monotonic()
        yield
        self.result["timings"][name] = round(time.monotonic() - began, 3)

    def dump(self, folder: Path, label: str) -> None:
        """Write every window of CLICK as JSON (with its controls) and PNG into *folder*.

        The PNG is a picture of the screen where the window is, so windows over it are in it.
        The result lists the files under the folder's name.
        """
        assert self.pid is not None
        folder.mkdir(parents=True, exist_ok=True)
        self._dump_count += 1
        written: list[Path] = self.result["files"].setdefault(folder.name, [])
        count = len(written)
        for window in self.desktop.windows(self.pid):
            # Skip a window that closed since it was listed (CLICK closing)
            if not self.desktop.exists(window.hwnd):
                continue
            # Listing windows and controls sends CLICK no message, and neither does the
            # screenshot. Windows draws a window that does not answer as a ghost window. The
            # dump of such a window gets no edit text and no PNG
            answers = self.desktop.idle(window.hwnd, IDLE_TIMEOUT)
            if not answers:
                self.log(
                    f"window {window.hwnd} does not answer. Its dump has no edit text and no PNG."
                )
            controls = []
            for control in self.desktop.controls(window.hwnd):
                row = asdict(control)
                if control.cls in ("Edit", "TEdit") and answers:
                    row["edit_text"] = self.desktop.read_text(control.hwnd)
                controls.append(row)
            base = folder / f"{self._dump_count:02d}-{label}-{window.hwnd}"
            info = {**asdict(window), "controls": controls}
            base.with_suffix(".json").write_text(json.dumps(info, indent=1), encoding="utf-8")
            written.append(base.with_suffix(".json"))
            if not answers:
                continue
            try:
                if self.desktop.screenshot(window.hwnd, base.with_suffix(".png")):
                    written.append(base.with_suffix(".png"))
            except Exception as exc:  # A screenshot is optional
                if self.desktop.exists(window.hwnd):
                    self.log(f"no screenshot of window {window.hwnd}: {exc}")
        self.log(f"dumped {len(written) - count} file(s) as {label} into {folder}")

    def record(self, label: str) -> None:
        if self.s.record or self.s.command == "record":
            self.dump(self.s.out / "record", label)

    # -- waiting --------------------------------------------------------------

    def wait[T](
        self,
        what: str,
        expected: list[Expect],
        until: Callable[[dict[str, Window]], T | None],
        *,
        exits: bool = False,
        unloading: bool = False,
        on_timeout: Callable[[], str] | None = None,
        timeout: float | None = None,
        answering: int | None = None,
    ) -> T:
        """Poll CLICK's windows until *until* returns something other than None or False.

        Any window that is neither the main frame nor one of *expected* aborts the run. The
        exception is a window that was open before the main frame first appeared (CLICK
        starting up, a splash screen), until the launch step ends. If CLICK exits, the run
        aborts too, unless *exits* is set. With *exits*, the wait ends when CLICK has exited.
        With *unloading*, the main window is expected whatever its title, because CLICK
        leaves the project's name out of the title while it closes or reads a project. A
        CLICK error box aborts at once (``check_error_boxes``), except one owned by the window
        that *answering* names (an instruction dialog whose OK was pressed). The wait gives up
        after *timeout* seconds (default ``Settings.timeout``). If *on_timeout* is given, the
        reason starts with the text that it returns.
        Every ``STATUS_EVERY`` seconds it logs the status bar, or that CLICK does not answer.
        """
        assert self.pid is not None
        limit = self.s.timeout if timeout is None else timeout
        deadline = time.monotonic() + limit
        next_status = time.monotonic() + STATUS_EVERY
        while True:
            if not self.desktop.alive(self.pid):
                if exits:
                    return True  # pyright: ignore[reportReturnType]
                raise ClickExited(f"CLICK exited while waiting for {what}")
            windows = self.desktop.windows(self.pid)
            self.check_error_boxes(
                [w for w in windows if answering is None or w.owner != answering]
            )
            found, unexpected = classify(windows, expected, main=self.main if unloading else None)
            unexpected = self._without_ignored(unexpected)
            if self.main is None and MAIN not in found:
                for window in unexpected:
                    if window.hwnd not in self._tolerated:
                        self._tolerated.add(window.hwnd)
                        self.log(
                            f"a window was open before the main window appeared: {_describe(window)}"
                        )
            elif self.main is None:
                self.main = found[MAIN].hwnd
                self.result["click"]["main_hwnd"] = self.main
                self.log(f"main window {self.main}: {found[MAIN].title!r}")
            elif MAIN in found and found[MAIN].hwnd != self.main:
                raise Aborted(f"a second main window: {_describe(found[MAIN])}")
            self.starting = [w for w in unexpected if w.hwnd in self._tolerated]
            if self.result["step"] == "launch":
                unexpected = [w for w in unexpected if w.hwnd not in self._tolerated]
            if unexpected:
                listed = "; ".join(_describe(w) for w in unexpected)
                raise Aborted(f"unexpected window while waiting for {what}: {listed}")
            value = until(found)
            if value is not None and value is not False:
                return value
            now = time.monotonic()
            if now > deadline:
                reason = f"timed out after {limit:g} s waiting for {what}"
                raise Aborted(f"{on_timeout()}. The runner {reason}" if on_timeout else reason)
            if now >= next_status and self.main is not None:
                next_status = now + STATUS_EVERY
                if self.desktop.idle(self.main, IDLE_TIMEOUT):
                    self.status_bar(None)
                else:
                    self.log(f"CLICK does not answer. The runner is still waiting for {what}.")
            time.sleep(self.s.poll)

    def check_error_boxes(self, windows: list[Window]) -> None:
        """Raise ``ClickErrorBox`` for a CLICK error box among *windows*.

        Nothing is pressed in it. The cleanup that follows leaves it open and ends CLICK. It
        does not disconnect, because a dialog is open.
        """
        for window in windows:
            if window.cls != "#32770":
                continue
            error = click_error(window, self.desktop.controls(window.hwnd))
            if error is not None:
                raise ClickErrorBox(*error)

    def _without_ignored(self, windows: list[Window]) -> list[Window]:
        """Return *windows* without the tooltips and drop shadows (``_IGNORED_CLASSES``).

        The method logs each of these windows the first time that it sees the window.
        """
        for window in windows:
            what = _ignored_as(window)
            if what is not None and window.hwnd not in self._ignored:
                self._ignored.add(window.hwnd)
                self.log(f"ignoring {what}: {_describe(window)}")
        return [w for w in windows if _ignored_as(w) is None]

    def only_main(self, found: dict[str, Window]) -> bool:
        """Return true when the main frame is alone, enabled and answering messages."""
        main = found.get(MAIN)
        return (
            main is not None
            and len(found) == 1
            and main.enabled
            and self.desktop.idle(main.hwnd, IDLE_TIMEOUT)
        )

    def controls(self, window: Window) -> list[Control]:
        return self.desktop.controls(window.hwnd)

    def press(self, window: Window, button: Control) -> None:
        """Post BM_CLICK to *button*, a button found among *window*'s controls."""
        if button.cls not in (
            "Button",
            "TButton",
            "TRadioButton",
            TNT_BUTTON,
        ) or button.hwnd not in {c.hwnd for c in self.controls(window)}:
            raise Aborted(f"{button.cls} {button.hwnd} is not a button of {_describe(window)}")
        self.log(f"press {button.text or button.cls}, id {button.id}, in {window.title!r}")
        self.desktop.press(button.hwnd)

    def send_press(self, window: Window, button: Control) -> bool:
        """Do what ``press`` does, but send BM_CLICK instead of posting it.

        Return True once the button has handled the click (``Desktop.send_press``).
        """
        if button.cls not in ("Button", "TButton") or button.hwnd not in {
            c.hwnd for c in self.controls(window)
        }:
            raise Aborted(f"{button.cls} {button.hwnd} is not a button of {_describe(window)}")
        self.log(f"press {button.text or button.cls} (sent), id {button.id}, in {window.title!r}")
        return self.desktop.send_press(button.hwnd)

    def command(self, command_id: int) -> None:
        assert self.main is not None
        name = self.desktop.command(self.main, command_id)
        self.log(f"command {name} ({command_id})")

    def read_status_bar(self) -> StatusBar | None:
        """Return the main window's status bar, read by SB_GETTEXT, or None if it cannot be read.

        CLICK's main window has two children with the status bar's id: an MFC bar
        (``Afx:StatusBar...``) and a common control. In a live run on 2026-11-15, SB_GETTEXT
        read the common control. The runner sends the MFC bar nothing. Call this method
        only while CLICK answers, because reading sends it messages.
        """
        assert self.main is not None
        for bar in self.desktop.controls(self.main):
            if (bar.parent, bar.id, bar.cls) != (self.main, STATUS_BAR_ID, "msctls_statusbar32"):
                continue
            try:
                panes = self.desktop.status_bar(bar.hwnd)
            except OSError as exc:
                if str(exc) not in self._status_errors:
                    self._status_errors.add(str(exc))
                    self.log(f"status bar: {exc}")
                return None
            return None if panes is None else StatusBar(tuple(panes))
        return None

    def status_bar(self, label: str | None) -> StatusBar | None:
        """Read and log the status bar, and keep it in the result under *label* if given."""
        status = self.read_status_bar()
        if status is None:
            self.log("status bar: cannot be read")
        else:
            self.log(f"status bar: {' | '.join(status.panes)}")
        if label is not None:
            self.result["status_bar"][label] = None if status is None else list(status.panes)
        return status

    # -- the steps ------------------------------------------------------------

    def refuse_checks(self) -> None:
        """Refuse to start unless the desktop is free, CLICK is installed and the CSV encodes."""
        name = self.desktop.input_desktop()
        if name != "Default":
            raise Refused(
                "the input desktop is locked or cannot be opened. Unlock the screen and run again."
                if name is None
                else f"the input desktop is {name!r}, not 'Default'. The screen may be locked. "
                "Unlock it and run again."
            )
        pids = self.desktop.click_processes()
        if pids:
            raise Refused(
                f"CLICK is already running (CLICK.exe pid {', '.join(map(str, pids))}). "
                "Close CLICK and run again."
            )
        hwnds = self.desktop.click_windows()
        if hwnds:
            raise Refused(
                f"a CLICK window is already open (hwnd {', '.join(map(str, hwnds))}). "
                "Close CLICK and run again."
            )
        if not self.s.exe.is_file():
            raise Refused(f"CLICK not found at {self.s.exe}. Give its path with --click-exe.")
        if self.s.command == "paste":
            assert self.s.csv is not None
            if not self.s.csv.is_file():
                raise Refused(f"no CSV at {self.s.csv}")
            if self.s.add_end:
                self.paste_csv = self.add_end(self.s.csv)
            try:
                self.prepare(self.paste_csv, None)
            except Exception as exc:
                raise Refused(f"cannot encode {self.paste_csv}: {exc}") from exc
        if self.s.command == "try":
            assert self.s.cases is not None
            if not self.s.cases.is_file():
                raise Refused(f"no cases file at {self.s.cases}")
            try:
                self.cases, self.nickname_addresses = load_cases(self.s.cases)
            except Exception as exc:
                raise Refused(f"cannot read the cases in {self.s.cases}: {exc}") from exc
            if not self.cases:
                raise Refused(f"{self.s.cases} lists no cases")
            contacts = {
                INSTRUCTIONS[c.instruction].title
                for c in self.cases
                if INSTRUCTIONS[c.instruction].kind == CONTACT
            }
            if contacts and not self.s.wire:
                # A contact placed at column A leaves the cursor at column B, where Delete
                # removes nothing
                raise Refused(
                    f"{', '.join(sorted(contacts))} is a contact. Run try with --wire to try it."
                )
            unwired = [c for c in self.cases if INSTRUCTIONS[c.instruction].refuses_wire(c)]
            if unwired and self.s.wire:
                # Syntax Check would report the inputs that --wire leaves unwired, and the
                # run would stop at the first such case that CLICK accepts
                reasons = dict.fromkeys(INSTRUCTIONS[c.instruction].wire_refusal for c in unwired)
                raise Refused(
                    f"try --wire cannot place {len(unwired)} case(s). The first is "
                    f"{unwired[0].name!r}. {' '.join(reasons)} --wire wires only an "
                    "instruction's first input, and it places no Next. CLICK's Syntax Check "
                    "would then report an error. Run try without --wire to try these cases."
                )
            if self.s.resume is not None:
                if self.s.resume.resolve() == self.s.out.resolve():
                    raise Refused(
                        "--resume names the same folder as --out. Give --resume the folder of an earlier run."
                    )
                self.load_resume()
        if self.s.command == "import":
            assert self.s.csv is not None
            if not self.s.csv.is_file():
                raise Refused(f"no CSV at {self.s.csv}")
            try:
                self.header, self.rows = split_rows(self.s.csv.read_bytes())
            except OSError as exc:
                raise Refused(f"cannot read {self.s.csv}: {exc}") from exc
            if self.s.each_row and not self.rows:
                raise Refused(f"{self.s.csv} has no rows after its header to import one by one")
        if self.s.command == "export-nicknames" and self.s.csv is not None:
            if not self.s.csv.is_file():
                raise Refused(f"no CSV at {self.s.csv} to import before the export")
        if self.s.write is not None and not self.s.write.is_file():
            raise Refused(f"no script at {self.s.write} to write into SC_.mdb")
        if self.s.command == "draw":
            assert self.s.steps is not None
            if not self.s.steps.is_file():
                raise Refused(f"no steps file at {self.s.steps}")
            try:
                self.drawing = load_drawing(self.s.steps)
            except Exception as exc:
                raise Refused(f"cannot read the steps in {self.s.steps}: {exc}") from exc
        if self.s.command in ("new", "draw") and self.s.cpu not in (*CPU_MODELS, NO_CPU):
            raise Refused(
                f"--cpu {self.s.cpu!r} is not a CPU that CLICK's new-project wizard lists. "
                f"Use one of {', '.join(CPU_MODELS)}, or {NO_CPU} for a project with no CPU."
            )
        if self.s.ini_add is not None and not self.s.ini_add.isascii():
            raise Refused(f"--ini-add is not ASCII: {self.s.ini_add!r}")
        for token in self.s.keys:
            if not token.startswith(("chars:", "text:", "find:")) and token not in _VIRTUAL_KEYS:
                raise Refused(
                    f"--key {token!r} is not a key the runner knows. "
                    f"Use one of {', '.join(_VIRTUAL_KEYS)}, or chars:TEXT, text:TEXT or find:TEXT."
                )
        if self.s.ok and self.s.cancel:
            raise Refused("--ok and --cancel both close the Address Picker. Give one of them.")

    def add_end(self, csv: Path) -> Path:
        """Return the ladder CSV that ``paste --add-end`` pastes in place of *csv*.

        If the last rung of *csv* is an unconditional end() (``ends_unconditionally``), the
        method returns *csv*. Otherwise it writes *csv* with ``END_ROW`` after its last line
        into ``DIR/pasted.csv``, and returns that file. ``added_end`` in the result
        says which of the two happened. The run is refused if *csv* cannot be read, or if
        laddercodec does not read the new file as *csv*'s rungs and then an unconditional
        end(). The rungs are compared with laddercodec's ``Rung ==``.
        """
        from laddercodec import read_csv

        try:
            rungs = read_csv(csv)
        except Exception as exc:
            raise Refused(f"cannot read {csv}: {exc}") from exc
        if ends_unconditionally(rungs):
            self.result["added_end"] = False
            self.log(f"{csv.name} ends with an unconditional end(). The runner adds no rung.")
            return csv
        pasted = self.s.out / "pasted.csv"
        pasted.write_bytes(with_end(csv.read_bytes()))
        self.result["files"]["pasted_csv"] = pasted
        try:
            added = read_csv(pasted)
        except Exception as exc:
            raise Refused(f"cannot read {pasted}, which is {csv.name} with end(): {exc}") from exc
        kept = added[:-1] == rungs
        if len(added) != len(rungs) + 1 or not kept or not ends_unconditionally(added):
            raise Refused(
                f"laddercodec reads {len(added)} rung(s) in {pasted}, which is {csv.name} with "
                f"end() added. It should read the {len(rungs)} rung(s) of {csv.name} and then "
                "an unconditional end()."
            )
        self.result["added_end"] = True
        self.log(
            f"{csv.name} does not end with an unconditional end(). The runner pastes {pasted}."
        )
        return pasted

    def launch(self) -> None:
        with self.step("launch"):
            self.pid = self.desktop.launch(self.s.exe)
            self.result["click"]["pid"] = self.pid
            self.log(f"started {self.s.exe}, pid {self.pid}")
            found = self.wait(
                "the main window with the What's New guide or Startup, and for every window "
                "that was open before the main window to close",
                [GUIDE, STARTUP],
                lambda f: (
                    f
                    if MAIN in f and (GUIDE.name in f or STARTUP.name in f) and not self.starting
                    else None
                ),
            )
            self.record("launched")
            if GUIDE.name in found:
                # A live run on 2026-11-20 found that CLICK 3.43's guide ignores WM_CLOSE and
                # a sent Escape. A posted Escape closes it, as the key that a user presses does
                self.log("close the What's New guide by Escape")
                self.desktop.post_key(found[GUIDE.name].hwnd, _VIRTUAL_KEYS["ESCAPE"])
                self.wait(
                    "Startup after the guide",
                    [GUIDE, STARTUP],
                    lambda f: STARTUP.name in f and GUIDE.name not in f,
                )
                self.record("guide_closed")

    def operations(self, *, unloading: bool = False) -> tuple[Window, list[Control]]:
        """Wait for Startup, and return it with its three textless buttons, from left to right.

        The buttons are Start a new project, Open an existing project and Connect to PLC.
        Raise Aborted if Startup has another number of textless buttons. *unloading* is passed
        to each wait (``Run.wait``).
        """
        startup = self.wait(
            "Startup", [STARTUP], lambda f: f.get(STARTUP.name), unloading=unloading
        )
        group = self.wait(
            "the 'Select an Operation' group",
            [STARTUP],
            lambda f: next(
                (
                    c
                    for c in self.controls(startup)
                    if c.cls == "TGroupBox" and c.text == "Select an Operation"
                ),
                None,
            ),
            unloading=unloading,
        )
        buttons = [
            c
            for c in self.controls(startup)
            if c.parent == group.hwnd and c.cls == "TButton" and c.text == ""
        ]
        if len(buttons) != 3:
            raise Aborted(f"Startup has {len(buttons)} textless operation button(s), expected 3")
        return startup, sorted(buttons, key=lambda c: c.rect[0])

    def close_startup(self) -> None:
        """Post Escape to Startup and wait until the main window is alone, so CLICK stays offline."""
        with self.step("startup"):
            startup = self.wait("Startup", [STARTUP], lambda f: f.get(STARTUP.name))
            self.log("close Startup by Escape")
            self.desktop.post_key(startup.hwnd, _VIRTUAL_KEYS["ESCAPE"])
            self.wait("Startup to close", [STARTUP], self.only_main)
            self.record("offline")

    def connect(self) -> None:
        with self.step("startup"):
            startup, buttons = self.operations()
            self.press(startup, buttons[-1])  # Connect to PLC

        with self.step("connect"):
            presses = 1
            found = self.press_connect()
            while CPU_TYPE_BOX.name in found:
                self.answer_cpu_type_box(found[CPU_TYPE_BOX.name], presses)
                presses += 1
                found = self.press_connect()

        if LOGIN.name in found:
            with self.step("login"):
                self.login(found[LOGIN.name])
        else:
            self.log("no Login dialog (the PLC has no password)")

        with self.step("dont_read"):
            prompt = self.wait(
                "the read-project question",
                [STARTUP, CONNECT, READ_PROMPT],
                lambda f: f.get(READ_PROMPT.name),
            )
            self.record("read_prompt")
            controls = self.controls(prompt)
            dont_read = _require(
                _child(controls, cls="Button", id=1028),
                "the read-project question's 'Don't read' (1028)",
            )
            if not dont_read.text.startswith("Don't read the project"):
                raise Aborted(f"button 1028 reads {dont_read.text!r}, expected 'Don't read ...'")
            ok = _require(
                _child(controls, cls="Button", id=1, text="OK"),
                "the read-project question's OK (1)",
            )
            self.press(prompt, dont_read)
            try:
                self.wait(
                    "'Don't read' to be checked",
                    [STARTUP, CONNECT, READ_PROMPT],
                    lambda f: self.desktop.button_checked(dont_read.hwnd) == 1,
                )
            except ClickErrorBox:
                raise
            except Aborted as exc:
                raise Aborted(
                    f"'Don't read' did not become checked after the press: {exc}"
                ) from exc
            self.press(prompt, ok)
            self.connected = True
            self.wait("the main window, connected", [STARTUP, CONNECT, READ_PROMPT], self.only_main)
            self.confirm_connected()
            self.record("connected")

    def answer_cpu_type_box(self, box: Window, presses: int) -> None:
        """Press OK in *box*, wait for the Connect dialog, then wait ``CPU_TYPE_WAIT`` seconds.

        *presses* counts the presses of Connect so far. Raise Aborted if *box* is not the box
        that says CLICK could not read the CPU type (``cpu_type_ok``). The runner presses
        nothing in it then. Also raise Aborted, and leave the box open, if *presses* is
        ``CPU_TYPE_TRIES``. Any other window that shows before Connect can be pressed again
        stops the run, as it does in every wait. That includes a second box with the same
        title.
        """
        ok = cpu_type_ok(self.controls(box))
        if ok is None:
            raise Aborted(f"unexpected window while waiting for {CONNECT_ANSWER}: {_describe(box)}")
        self.record(f"cpu_type_box{presses}")
        if presses >= CPU_TYPE_TRIES:
            raise Aborted(
                f"CLICK could not read the PLC's CPU type after {presses} presses of Connect. "
                f"Each press showed the box {box.title!r} that starts {CPU_TYPE_LINE!r}. "
                "The PLC may still hold the connection of a CLICK that crashed. "
                "Wait a few minutes, then run again."
            )
        self.log(
            f"CLICK could not read the PLC's CPU type (Connect press {presses} of "
            f"{CPU_TYPE_TRIES}). The runner presses the box's OK and presses Connect again in "
            f"{CPU_TYPE_WAIT:g} s."
        )
        self.press(box, ok)

        def closed(found: dict[str, Window]) -> bool:
            shown = found.get(CPU_TYPE_BOX.name)
            if shown is not None and shown.hwnd != box.hwnd:
                raise Aborted(
                    f"unexpected window while waiting for the CPU-type box to close: "
                    f"{_describe(shown)}"
                )
            return shown is None and CONNECT.name in found and found[CONNECT.name].enabled

        self.wait(
            "the CPU-type box to close and the Connect dialog to be enabled",
            [STARTUP, CONNECT, CPU_TYPE_BOX],
            closed,
        )
        again = time.monotonic() + CPU_TYPE_WAIT
        self.wait(
            f"{CPU_TYPE_WAIT:g} s to pass before Connect is pressed again",
            [STARTUP, CONNECT],
            lambda _: time.monotonic() >= again,
            timeout=CPU_TYPE_WAIT + self.s.timeout,
        )

    def press_connect(self) -> dict[str, Window]:
        """Press Connect once the dialog lists one PLC, and return the windows that answer it.

        The answer is the Login dialog, the read-project question or ``CPU_TYPE_BOX``.
        """
        connect = self.wait(
            "Connect to CLICK PLC", [STARTUP, CONNECT], lambda f: f.get(CONNECT.name)
        )
        plc_list = _require(
            self.wait(
                "the PLC list",
                [STARTUP, CONNECT],
                lambda f: _child(self.controls(connect), cls="SysListView32", id=20061),
            ),
            "the Connect dialog's PLC list",
        )
        last: list[int | None] = [None]
        since = [time.monotonic()]

        def lists(items: int | None) -> str:
            if items is None:
                return "the Connect dialog's PLC list does not answer"
            return f"the Connect dialog lists {items} PLC(s)"

        def listed(_: dict[str, Window]) -> bool:
            # Done when the list has one row, unchanged for PLC_SETTLE seconds, and
            # Connect is enabled. Two or more rows stop the run. The list is owner-drawn.
            # CLICK paints its own highlight and connects to its current row, and the
            # list reports no selection. So the runner selects nothing.
            items = self.desktop.list_view_items(plc_list.hwnd)
            if items != last[0]:
                last[0], since[0] = items, time.monotonic()
                return False
            if items is None or time.monotonic() - since[0] < PLC_SETTLE:
                return False
            if items >= 2:
                raise Aborted(
                    f"{lists(items)}, and the runner connects only when it lists exactly 1"
                )
            button = _child(self.controls(connect), cls="Button", id=1, text="Connect")
            return items == 1 and button is not None and button.enabled

        self.wait(
            "one PLC in the list",
            [STARTUP, CONNECT],
            listed,
            on_timeout=lambda: lists(last[0]),
        )
        self.log(f"PLC list: 1 row for {PLC_SETTLE:g} s")
        self.record("connect_dialog")
        controls = self.controls(connect)
        same_lan = _require(
            _child(controls, cls="Button", id=20059),
            "the Connect dialog's 'In the same LAN' (20059)",
        )
        if not (
            same_lan.text.startswith("In the same LAN")
            and same_lan.visible
            and self.desktop.button_checked(same_lan.hwnd) == 1
        ):
            raise Aborted(
                "the Connect dialog does not scan the same LAN. The runner needs button 20059 to "
                "read 'In the same LAN', to be visible and to be checked. "
                f"It reads {same_lan.text!r}, and visible is {same_lan.visible}."
            )
        button = _require(
            _child(controls, cls="Button", id=1, text="Connect"), "the Connect button"
        )
        items = self.desktop.list_view_items(plc_list.hwnd)
        if items != 1:
            raise Aborted(
                f"{lists(items)} as Connect is about to be pressed, and the runner connects "
                "only when it lists exactly 1"
            )
        self.press(connect, button)
        return self.wait(
            CONNECT_ANSWER,
            [STARTUP, CONNECT, LOGIN, READ_PROMPT, CPU_TYPE_BOX],
            lambda f: f if {LOGIN.name, READ_PROMPT.name, CPU_TYPE_BOX.name} & f.keys() else None,
        )

    def confirm_connected(self) -> None:
        """Wait for the status bar to name the PLC (the one ``--plc`` names, if given).

        The runner reads the bar until the wait times out. Then a bar that was read but named
        no PLC stops the run. A bar that was never read leaves the connection unconfirmed,
        and the run goes on. With ``--plc``, a bar that was never read cannot confirm that
        the PLC is the one named, so the run stops.
        """
        last: list[StatusBar | None] = [None]

        def named(found: dict[str, Window]) -> StatusBar | None:
            if not self.only_main(found):
                return None
            status = self.read_status_bar()
            if status is None:
                return None
            last[0] = status
            if status.plc and self.s.plc is not None and status.plc_name != self.s.plc:
                raise Aborted(f"connected to {status.plc}, not to the PLC named {self.s.plc!r}")
            return status if status.plc else None

        def shows() -> str:
            if last[0] is not None:
                return f"the status bar names no PLC ({' | '.join(last[0].panes)})"
            if self.s.plc is None:
                raise _Unconfirmed
            return f"the status bar cannot be read to confirm the PLC named {self.s.plc!r}"

        try:
            status = self.wait(
                "the status bar to name the PLC connected to",
                [STARTUP, CONNECT, READ_PROMPT],
                named,
                on_timeout=shows,
            )
        except _Unconfirmed:
            self.status_bar("connected")
            self.log("the connection is unconfirmed: the status bar cannot be read")
            return
        self.result["status_bar"]["connected"] = list(status.panes)
        self.result["plc"] = status.plc
        self.log(f"connected to {status.plc} (status bar: {' | '.join(status.panes)})")

    def login(self, login: Window) -> None:
        self.record("login")
        controls = self.controls(login)
        user = _require(
            _child(controls, cls="Edit", id=20141), "the Login dialog's User Type (20141)"
        )
        password = _require(
            _child(controls, cls="Edit", id=20142), "the Login dialog's Password (20142)"
        )
        ok = _require(
            _child(controls, cls="Button", id=18002, text="OK"), "the Login dialog's OK (18002)"
        )
        prefilled = self.desktop.read_text(user.hwnd)
        if prefilled is None:
            raise Aborted("User Type did not answer WM_GETTEXT")
        if prefilled:
            self.log(f"User Type: {prefilled!r} (prefilled by CLICK)")
        else:
            self.desktop.set_text(user.hwnd, self.s.user_type)
            if self.desktop.read_text(user.hwnd) != self.s.user_type:
                raise Aborted("User Type does not read back the text that the runner set in it")
            self.log(f"User Type: {self.s.user_type!r} (filled in by the runner)")
        if not self.desktop.set_text(password.hwnd, self.s.password):
            raise Aborted("Password did not answer WM_SETTEXT")
        self.log(f"password set ({len(self.s.password)} characters)")
        self.press(login, ok)

        def answered(found: dict[str, Window]) -> Window | None:
            if LOGIN.name in found:
                failed = _child(self.controls(found[LOGIN.name]), cls="Static", id=20144)
                if failed is not None and failed.visible:
                    raise Aborted(f"CLICK refused the login: {failed.text!r}")
            return found.get(READ_PROMPT.name)

        self.wait(
            "the read-project question after Login",
            [STARTUP, CONNECT, LOGIN, READ_PROMPT],
            answered,
        )

    # -- new: a project for a CPU, through CLICK's new-project wizard ----------------

    def new_project(self) -> NewProject:
        """Make a project for ``--cpu`` through Startup's Start a new project, save it, and check it.

        CLICK stays offline. The runner picks the CPU in Select a CPU Module (``pick_cpu``) and
        presses OK. If User Account Setup shows, the runner presses its Cancel. The project's
        admin account then has no password, which is how CLICK makes it. For ``NO_CPU``, the
        runner presses Cancel in Select a CPU Module instead (``cancel_cpu``), and then closes
        Startup with WM_CLOSE. Once the main window is alone, the runner saves the project as
        ``DIR/<model>.ckp``, or ``DIR/none.ckp`` for ``NO_CPU``, and copies CLICK's files into
        ``DIR/click/``. Then it reads the CPU and modules from that Project.ini
        (``check_new_project``).
        """
        assert self.s.cpu is not None and self.pid is not None
        model = None if self.s.cpu == NO_CPU else self.s.cpu
        wizard = [STARTUP, NEW_CPU, USER_ACCOUNTS]
        with self.step("startup"):
            startup, buttons = self.operations()
            self.press(startup, buttons[0])  # Start a new project
        with self.step("cpu"):
            form = self.wait(
                "Select a CPU Module",
                [STARTUP, NEW_CPU],
                lambda f: (
                    f[NEW_CPU.name] if NEW_CPU.name in f and f[NEW_CPU.name].enabled else None
                ),
            )
            self.record("cpu_form")
            if model is None:
                startup = self.cancel_cpu(form)
                shown = None
            else:
                shown = self.choose_cpu(form, model)
        if model is None:
            with self.step("close_startup"):
                # Live runs confirmed WM_CLOSE for this Startup. close_startup posts Escape to
                # the first Startup, because live runs confirmed Escape there
                self.log("close Startup")
                self.desktop.close(startup.hwnd)
                self.wait("the main window alone after Startup closed", [STARTUP], self.only_main)
        if isinstance(shown, Window):
            with self.step("user_accounts"):
                self.cancel_user_accounts(shown)
                self.result["user_accounts"] = "cancelled"
        with self.step("new_project"):
            # With no CPU, close_startup has already waited for the main window alone
            expected = [] if model is None else wizard
            self.wait("the main window with the new project", expected, self.only_main)
            self.status_bar("new_project")
            self.record("new_project")
            # The temp folder is named after the main window's hwnd, and a terminated CLICK
            # leaves its folder. So a CLICK that gets an earlier CLICK's hwnd can find that
            # CLICK's Scr*.tmp files there. save() stops if the save does not rewrite them
            assert self.main is not None
            self._scr_before = _scr_state(self.desktop.temp_dir(self.main))
            if self._scr_before:
                names = [name for name, _, _ in self._scr_before]
                self.result["scr_before_save"] = names
                self.log(f"CLICK's temp folder holds {', '.join(names)} before the save")
        ckp = self.save()
        with self.step("check"):
            self.check_new_project(model)
        assert self.main is not None
        return NewProject(model, ckp, self.pid, self.main, self.desktop.temp_dir(self.main))

    def cancel_cpu(self, form: Window) -> Window:
        """Press Cancel in Select a CPU Module, and return Startup once it is enabled again.

        After the Cancel, CLICK shows Startup again, and the main window stays disabled behind
        it.
        """
        cancel = _require(
            _labelled(self.controls(form), "TButton", "Cancel"), "Select a CPU Module's Cancel"
        )
        self.press(form, cancel)
        startup = self.wait(
            "Startup after Select a CPU Module's Cancel",
            [STARTUP, NEW_CPU],
            lambda f: (
                f[STARTUP.name]
                if NEW_CPU.name not in f and STARTUP.name in f and f[STARTUP.name].enabled
                else None
            ),
        )
        self.record("cpu_cancelled")
        return startup

    def choose_cpu(
        self, form: Window, model: str, *, label: str = "", unloading: bool = False
    ) -> Window | bool:
        """Pick *model* in Select a CPU Module, press its OK, and wait for what CLICK shows next.

        Return User Account Setup if CLICK shows it, or True once the main window is alone.
        The ``--record`` dump after the pick is labelled *label* followed by ``cpu_picked``.
        *unloading* is passed to each wait (``Run.wait``).
        """
        self.pick_cpu(form, model, unloading=unloading)
        self.record(f"{label}cpu_picked")
        ok = _require(_labelled(self.controls(form), "TButton", "OK"), "Select a CPU Module's OK")
        self.press(form, ok)
        # The main window is disabled until Startup closes, and Startup stays open while User
        # Account Setup shows. So the main window alone means that it did not show
        return self.wait(
            "User Account Setup or the main window alone",
            [STARTUP, NEW_CPU, USER_ACCOUNTS],
            lambda f: f.get(USER_ACCOUNTS.name) or self.only_main(f),
            unloading=unloading,
        )

    def cancel_user_accounts(self, accounts: Window, *, label: str = "") -> None:
        """Press Cancel in User Account Setup. The project's admin account then has no password.

        The ``--record`` dump is labelled *label* followed by ``user_accounts``.
        """
        self.record(f"{label}user_accounts")
        cancel = _require(
            _labelled(self.controls(accounts), TNT_BUTTON, "Cancel"),
            "User Account Setup's Cancel",
        )
        self.press(accounts, cancel)

    def pick_cpu(self, form: Window, model: str, *, unloading: bool = False) -> None:
        """Select *model* in the form's list of CPUs: Home, then Down once for each row above it.

        The keys are sent to the list only. The run stops if the list does not show *model*,
        or if the list does not select it once the keys are handled. The method stores the
        list's items in the result's ``cpu_list``.
        """
        boxes = [c for c in self.controls(form) if c.cls == "TListBox"]
        if len(boxes) != 1:
            raise Aborted(f"Select a CPU Module has {len(boxes)} list box(es), not one")
        box = boxes[0]
        read = self.desktop.list_box(box.hwnd)
        if read is None:
            raise Aborted("the list of CPUs does not answer")
        items, _ = read
        self.result["cpu_list"] = items
        if model not in items:
            raise Aborted(f"the list of CPUs does not show {model}. It shows {', '.join(items)}.")
        row = items.index(model)
        for vk in [_VIRTUAL_KEYS["HOME"], *[_VIRTUAL_KEYS["DOWN"]] * row]:
            if not self.desktop.send_key(box.hwnd, vk):
                raise Aborted("the list of CPUs did not answer a key")
        self.log(f"pick {model}: Home, then Down {row} time(s)")

        def picked(_: dict[str, Window]) -> bool:
            read = self.desktop.list_box(box.hwnd)
            return read is not None and read[1] == row and read[0][row] == model

        self.wait(
            f"the list of CPUs to select {model}", [STARTUP, NEW_CPU], picked, unloading=unloading
        )

    def check_new_project(self, model: str | None) -> None:
        """Read the CPU and modules from ``DIR/click/Project.ini`` into the result's ``project``.

        pyclickplc's ``read_modules`` reads them. ``project`` also keeps the file's [Sec21]
        lines, where CLICK writes the CPU and the modules. The run stops if pyclickplc cannot
        read the file, or if the file lists a module whose ID pyclickplc does not know. It also
        stops if the file names another CPU than *model*. With *model* None, the run stops if
        the file names any CPU.
        """
        from pyclickplc import read_modules

        from clicknick.services.sim_hardware import position_name

        ini = self.s.out / "click" / "Project.ini"
        try:
            modules = read_modules(ini)
        except (OSError, ValueError) as exc:
            raise Aborted(f"pyclickplc cannot read the modules in {ini}: {exc}") from exc
        saved = modules.cpu.model if modules.cpu is not None else None
        self.result["project"] = {
            "cpu": saved,
            "slots": {str(n): m.model for n, m in modules.slots.items()},
            "expansions": {str(n): m.model for n, m in modules.expansions.items()},
            "sec21": _ini_section(ini.read_bytes(), "Sec21"),
        }
        self.log(f"Project.ini: {self.result['project']}")
        if modules.unknown:
            # pyclickplc leaves such a module out of the CPU, the slots and the expansions.
            listed = ", ".join(
                f"{position_name(m.location, m.position)} (module ID {m.module_id})"
                for m in modules.unknown
            )
            noun = (
                "a module that pyclickplc does not know"
                if len(modules.unknown) == 1
                else "modules that pyclickplc does not know"
            )
            raise Aborted(f"{ini} lists {noun}: {listed}")
        if saved == model:
            return
        if model is None:
            raise Aborted(
                f"the saved Project.ini names the CPU {saved}. A project for --cpu {NO_CPU} "
                "must name no CPU."
            )
        named = "no CPU" if saved is None else f"the CPU {saved}"
        raise Aborted(f"the saved Project.ini names {named}, not {model}")

    def file_new(self) -> dict[str, Any]:
        """Make a project for ``--cpu`` by File > New Project, while CLICK has a project open.

        An ``on_new_project`` hook can call this. The runner posts File > New Project. If CLICK
        asks whether to save the open project, the runner presses No only if the box passes
        ``save_changes_no``. The box must name the open project's file and have the buttons
        Yes, No and Cancel. Any other box stops the run, and so does a second box after No.
        Then the runner presses Start a new project on Startup, picks ``--cpu`` and presses OK
        (``choose_cpu``). If User Account Setup shows, the runner presses its Cancel. The step
        ends once the main window is alone, its title names a project, and SC_.mdb has been
        unchanged for ``NEW_SETTLE`` seconds.

        Return the step's entry. The runner also stores it in the result under ``file_new``.
        The entry has these keys:

        - ``title_before`` and ``title_after``: the main window's title before the command
          and at the end;
        - ``save_changes``: the text of CLICK's question, or None if CLICK did not ask;
        - ``user_accounts``: ``cancelled`` if User Account Setup showed, otherwise None;
        - ``main``: the main window's hwnd. A second main window stops the run;
        - ``temp``: CLICK's temp folder for that window (``click_temp_dir``);
        - ``temp_created_before`` and ``temp_created_after``: the folder's creation time in
          nanoseconds (``st_birthtime_ns``). A difference shows that CLICK made the folder
          again;
        - ``files_after``: the names in the temp folder at the end, files and folders.

        The project is not saved. A new project has no Scr*.tmp until it is saved.
        """
        assert self.main is not None and self.pid is not None
        model = self.s.cpu
        if model not in CPU_MODELS:
            raise Aborted(f"File > New Project needs a CPU that the wizard lists, not {model!r}")
        temp = self.desktop.temp_dir(self.main)
        entry: dict[str, Any] = {
            "title_before": None,
            "save_changes": None,
            "user_accounts": None,
            "title_after": None,
            "main": self.main,
            "temp": temp,
            "temp_created_before": temp.stat().st_birthtime_ns,
            "temp_created_after": None,
            "files_after": None,
        }
        self.result["file_new"] = entry
        with self.step("file_new"):
            self.wait("the main window alone", [], self.only_main)
            entry["title_before"] = self.main_title()
            self.command(NEW_PROJECT)
            shown = self.wait(
                "Startup or CLICK's question whether to save",
                [SAVE_CHANGES, STARTUP],
                lambda f: f.get(SAVE_CHANGES.name) or f.get(STARTUP.name),
                unloading=True,
            )
            if shown.cls == SAVE_CHANGES.cls:
                self.answer_save_changes(shown, entry)
                answered = shown.hwnd

                def startup_alone(found: dict[str, Window]) -> bool:
                    box = found.get(SAVE_CHANGES.name)
                    if box is not None and box.hwnd != answered:
                        raise Aborted(
                            "a second box after No in CLICK's question whether to save: "
                            f"{_describe(box)}"
                        )
                    return STARTUP.name in found and box is None

                self.wait(
                    "Startup after the question whether to save",
                    [SAVE_CHANGES, STARTUP],
                    startup_alone,
                    unloading=True,
                )
            startup, buttons = self.operations(unloading=True)
            self.record("file_new_startup")
            self.press(startup, buttons[0])  # Start a new project
            form = self.wait(
                "Select a CPU Module",
                [STARTUP, NEW_CPU],
                lambda f: (
                    f[NEW_CPU.name] if NEW_CPU.name in f and f[NEW_CPU.name].enabled else None
                ),
                unloading=True,
            )
            self.record("file_new_cpu_form")
            shown = self.choose_cpu(form, model, label="file_new_", unloading=True)
            if isinstance(shown, Window):
                self.cancel_user_accounts(shown, label="file_new_")
                entry["user_accounts"] = "cancelled"
            mdb = temp / "SC_.mdb"
            held: list[Any] = [None, 0.0]

            def made(found: dict[str, Window]) -> bool:
                main = found.get(MAIN)
                if main is None or _project_file(main.title) is None or not self.only_main(found):
                    held[0] = None
                    return False
                state, now = _file_state(mdb), time.monotonic()
                if state is None or state != held[0]:
                    held[:] = [state, now]
                    return False
                return now - held[1] >= NEW_SETTLE

            self.wait(
                "the new project's SC_.mdb to settle",
                [STARTUP, NEW_CPU, USER_ACCOUNTS],
                made,
                unloading=True,
                timeout=self.s.paste_timeout,
            )
            self.status_bar("file_new")
            self.record("file_new_made")
            entry.update(
                title_after=self.main_title(),
                temp_created_after=temp.stat().st_birthtime_ns,
                files_after=sorted(p.name for p in temp.iterdir()),
            )
            # Forget the old project's Scr*.tmp files. The project that File > New Project made
            # has none until it is saved.
            self._scr_before = _scr_state(temp)
            self.log(f"File > New Project: {entry}")
        return entry

    def answer_save_changes(self, box: Window, entry: dict[str, Any]) -> None:
        """Press No in CLICK's question whether to save the open project.

        The box must pass ``save_changes_no`` for the project that ``title_before`` names.
        Otherwise the run stops, and the runner presses nothing.
        """
        self.record("file_new_save_changes")
        controls = self.controls(box)
        project = _project_file(entry["title_before"] or "")
        no = save_changes_no(controls, project)
        if no is None:
            texts = [c.text for c in controls if c.text]
            raise Aborted(
                "CLICK asked something the runner does not answer after File > New Project "
                f"with {project!r} open: {texts!r}"
            )
        entry["save_changes"] = next(c.text for c in controls if c.cls == "Static" and c.text)
        self.press(box, no)

    def main_title(self) -> str | None:
        """Return the main window's title, or None if CLICK shows no main window."""
        assert self.pid is not None
        main = classify(self.desktop.windows(self.pid), [], main=self.main)[0].get(MAIN)
        return main.title if main is not None else None

    def paste(self) -> None:
        assert self.main is not None and self.paste_csv is not None
        with self.step("paste"):
            mdb = self.desktop.temp_dir(self.main) / "SC_.mdb"
            if not mdb.is_file():
                raise Aborted(f"CLICK's SC_.mdb is not at {mdb}")
            prepared = self.prepare(self.paste_csv, mdb)
            if prepared.mdb_error:
                raise Aborted(f"cannot add the CSV's addresses to {mdb}: {prepared.mdb_error}")
            self.log(
                f"encoded {prepared.rung_count} rung(s) in {len(prepared.payload)} bytes and added "
                f"{prepared.addresses_inserted} address(es) to SC_.mdb"
            )
            self.result["rungs"] = {"pasted": prepared.rung_count, "saved_main": None, "same": None}
            self._scr_before = _scr_state(mdb.parent)
            if self._scr_before:
                names = [name for name, _, _ in self._scr_before]
                self.result["scr_before_paste"] = names
                self.log(f"CLICK's temp folder holds {', '.join(names)} before the first save")
            self.paste_payload(prepared.payload, prepared.rung_count)

    def paste_payload(
        self, payload: bytes, rungs: int, *, before: str = "before_paste", after: str = "pasted"
    ) -> str:
        """Paste *payload*, CLICK's clipboard data for *rungs* rungs, at the ladder's cursor.

        The runner waits until the main window is alone, puts *payload* on the clipboard,
        posts Paste and waits until CLICK has pasted (``_pasted``). It records the status bar
        in the result's ``status_bar`` under the labels *before* and *after*, and with
        ``--record`` it dumps CLICK's windows under the label *after*. Return how the wait saw
        the paste end. ``paste`` calls this method, and so can ``on_new_project``.
        """
        self.wait("the main window alone", [], self.only_main)
        before_bar = self.status_bar(before)
        main = self.main
        assert main is not None
        self.on_clipboard("paste", "set", lambda: self.desktop.set_clipboard(payload, main))
        self.command(PASTE)
        how = self.wait(
            "CLICK to finish the paste",
            [],
            self._pasted(before_bar, rungs),
            timeout=self.s.paste_timeout,
        )
        self.log(f"paste done: {how}")
        self.status_bar(after)
        self.record(after)
        return how

    def _pasted(
        self, before: StatusBar | None, rungs: int
    ) -> Callable[[dict[str, Window]], str | None]:
        """Return the condition for ``wait`` that says the paste is done.

        CLICK freezes while it pastes and shows nothing when it is done. The paste is done
        when CLICK answers again on ``RESPONSIVE_POLLS`` polls in a row, with the main window
        alone and enabled. If the status bar showed a cursor or a step count before the
        paste, it must then also show the rungs pasted (``StatusBar.shows_paste``). If CLICK
        answers for ``Settings.timeout`` seconds without that, the run aborts. The decoded
        save is the final check (``check_landed``).
        """
        answered = [0]
        since: list[float | None] = [None]

        def done(found: dict[str, Window]) -> str | None:
            if not self.only_main(found):
                answered[0], since[0] = 0, None
                return None
            answered[0] += 1
            if answered[0] < RESPONSIVE_POLLS:
                return None
            polls = f"CLICK answers on {RESPONSIVE_POLLS} polls in a row"
            if before is None or (before.rung is None and before.steps is None):
                return f"{polls} (no status bar to check it with)"
            now = self.read_status_bar()
            if now is None:
                return f"{polls} (the status bar no longer reads)"
            if now.shows_paste(before, rungs):
                return (
                    f"{polls}, and its status bar shows rung {now.rung}, {now.steps} step(s) "
                    f"(before: rung {before.rung}, {before.steps} step(s))"
                )
            if since[0] is None:
                since[0] = time.monotonic()
            elif time.monotonic() - since[0] > self.s.timeout:
                raise Aborted(
                    f"CLICK answers again, but after {self.s.timeout:g} s its status bar does "
                    f"not show the {rungs} rung(s) pasted. It shows {' | '.join(now.panes)}. "
                    f"Before the paste it showed {' | '.join(before.panes)}."
                )
            return None

        return done

    def syntax_check(self) -> None:
        with self.step("syntax_check"):
            self.result["syntax_check"] = self.check_syntax()
            self.record("syntax_checked")

    def check_syntax(self) -> dict[str, Any]:
        """Run Syntax Check, wait for its result in Output and return it.

        The result holds the text, the counts, and the project it names (``project``, the
        stem of the file that the main window's title names). The runner empties Output first
        (WM_SETTEXT), so a check whose text matches the one before is still seen to finish.
        Without this, a live run on 2026-11-15 waited until it timed out for a second check
        whose text was the same as the first's.
        """
        assert self.main is not None
        controls = self.desktop.controls(self.main)
        bars = {
            c.hwnd for c in controls if c.cls.startswith("Afx:ControlBar") and c.text == "Output"
        }
        output = _require(
            next(
                (c for c in controls if c.cls == "Edit" and c.id == 1005 and c.parent in bars),
                None,
            ),
            "the Output pane's Edit (1005)",
        )
        main = classify(self.desktop.windows(self.pid), [])[0].get(MAIN)
        project = _project_file(main.title) if main is not None else None
        if project is None:
            raise Aborted("the main window's title names no project")
        # The check lists what it finds, then "<project> - N error(s), M warning(s)" last
        total = re.compile(
            rf"^{re.escape(Path(project).stem)} - (\d+) error\(s\), (\d+) warning\(s\)\s*$",
            re.MULTILINE,
        )
        self.desktop.set_text(output.hwnd, "")
        before = self.desktop.read_text(output.hwnd)
        self.command(SYNTAX_CHECK)
        posts = [time.monotonic()]

        def finished(found: dict[str, Window]) -> tuple[str, re.Match[str]] | None:
            if not self.only_main(found):
                return None
            text = self.desktop.read_text(output.hwnd)
            if not text or text == before:
                if (
                    len(posts) < SYNTAX_POSTS
                    and time.monotonic() - posts[-1] >= SYNTAX_REPOST_AFTER
                ):
                    self.log(
                        f"Output is still empty after {SYNTAX_REPOST_AFTER:g} s. Posting Syntax Check again."
                    )
                    self.command(SYNTAX_CHECK)
                    posts.append(time.monotonic())
                return None
            matches = list(total.finditer(text))
            return (text, matches[-1]) if matches else None

        text, match = self.wait(
            f"the Syntax Check result in Output ('{Path(project).stem} - ...')",
            [],
            finished,
            timeout=self.s.paste_timeout,
        )
        self.log(f"Syntax Check: {match.group(0).strip()}")
        return {
            "text": text,
            "errors": int(match.group(1)),
            "warnings": int(match.group(2)),
            "project": Path(project).stem,
        }

    # -- draw: rungs built in CLICK's ladder editor ---------------------------

    def draw(self) -> None:
        """Take STEPS.json's steps in CLICK's ladder editor, then check and save the project.

        The runner adds each subroutine and takes its steps, then shows the main program and
        takes its steps. The first step that CLICK refuses ends the drawing. The runner then
        runs Syntax Check on what was drawn, saves the project as ``DIR/drawn.ckp`` and copies
        CLICK's files into ``DIR/drawn/click/``.
        """
        assert self.drawing is not None and self.main is not None
        with self.step("draw"):
            drawn = True
            for name, steps in self.drawing.subroutines.items():
                self.add_subroutine(name)
                drawn = self.draw_program(name, steps)
                if not drawn:
                    break
            if drawn:
                if self.drawing.subroutines:
                    self.show_program(MAIN_PROGRAM)
                self.draw_program(MAIN_PROGRAM, self.drawing.main)
        self.syntax_check()
        ckp = (self.s.out / "drawn.ckp").resolve()
        temp = self.desktop.temp_dir(self.main)
        with self.step("save_drawn"):
            self.save_as(ckp, temp, prefix="drawn_")
            click = self.copy_temp(temp, self.s.out / "drawn" / "click")
            self.result["drawn"] = {
                "ckp": ckp,
                "click": click,
                "csv": None,
                "main": None,
                "subroutines": None,
            }

    def draw_program(self, program: str, steps: list[dict[str, Any]]) -> bool:
        """Take *steps* in the program that CLICK shows. Return False if CLICK refused one.

        Each step's entry in ``steps`` holds the cursor before and after it, and the keys
        that the runner sent. A refused step's entry, and ``refused``, say why.
        """
        for index, step in enumerate(steps, 1):
            entry: dict[str, Any] = {
                "program": program,
                "index": index,
                "step": step,
                "before": str(self.cursor()),
            }
            self.result["steps"].append(entry)
            what = f"{program} step {index}"
            self.log(f"{what}: {step}")
            if "at" in step:
                entry["keys"] = []
                reason = self.draw_at(entry, _cell(step["at"]))
            elif "wire" in step:
                entry["keys"] = []
                reason = self.draw_wire(entry, step["wire"], _cell(step["to"]))
            else:
                reason = self.draw_place(what, entry, step)
            entry["after"] = str(self.cursor())
            if reason is None:
                entry["outcome"] = "done"
                continue
            entry.update(outcome="refused", reason=reason)
            self.result["refused"] = {"program": program, "index": index, "reason": reason}
            self.log(f"{what} refused: {reason}")
            return False
        return True

    def draw_at(self, entry: dict[str, Any], target: Cell) -> str | None:
        """Move the cursor to *target* with keys, as a person does. Return None once it is there.

        The runner sends Down or Up until the cursor is on *target*'s rung and row. Both keep
        the column. Then it sends End for AF, or Home for A. For another column, it sends
        Home if the cursor is right of it, then Right until the cursor reaches it. Right moves
        to the next object on the row. If a key does not move the cursor, or moves it past
        *target*, the runner stops there and returns why.
        """
        here = self.cursor()
        while here.line != target.line:
            key = "DOWN" if here.line < target.line else "UP"
            moved = self.ladder_key(key, entry["keys"])
            if moved.line == here.line:
                return f"{key} does not move the cursor from {here}"
            if key == "DOWN":
                past = moved.line > target.line
            else:
                past = moved.line < target.line
            if past:
                return f"{key} moved the cursor from {here} to {moved}, past {target}"
            here = moved
        if here.column != target.column:
            if target.column == "AF":
                here = self.ladder_key("END", entry["keys"])
            elif target.column == "A" or here.index > target.index:
                here = self.ladder_key("HOME", entry["keys"])
            while here.line == target.line and here.index < target.index:
                moved = self.ladder_key("RIGHT", entry["keys"])
                if moved == here:
                    return f"RIGHT does not move the cursor from {here}"
                if moved.line != target.line or moved.index > target.index:
                    return f"RIGHT moved the cursor from {here} to {moved}, past {target}"
                here = moved
        if here != target:
            return f"the keys left the cursor at {here}, not at {target}"
        return None

    def draw_wire(self, entry: dict[str, Any], direction: str, to: Cell) -> str | None:
        """Draw a wire with Ctrl and an arrow key. Return None if the cursor then is on *to*.

        Ctrl+Right draws a wire from the cursor to the next instruction on the row, or to AF.
        Ctrl+Up and Ctrl+Down draw a vertical wire on the left edge of the cursor's cell.
        """
        before = self.cursor()
        moved = self.ladder_key(WIRES[direction], entry["keys"], ctrl=True)
        if moved != to:
            return (
                f"Ctrl+{direction.capitalize()} moved the cursor from {before} to {moved}, "
                f"not to {to}"
            )
        return None

    def draw_place(self, what: str, entry: dict[str, Any], step: dict[str, Any]) -> str | None:
        """Place *step*'s instruction at the cursor, then check where the cursor ended.

        Return None if the cursor is where ``Piece.lands`` says. Otherwise return why: the
        reason from ``place_piece``, or the cell where the cursor ended.
        """
        kind = step["place"]
        piece = PIECES[kind]
        before = self.cursor()
        reason = self.place_piece(what, entry, piece, step)
        if reason is not None:
            return reason
        after = self.settled_cursor()
        lands = piece.lands(before)
        if lands is None:
            return f"the cursor is at {after} after the {kind}, and AF has no column after it"
        if after != lands:
            return f"the cursor is at {after} after the {kind}, not at {lands}"
        return None

    def place_piece(
        self, what: str, entry: dict[str, Any], piece: Piece, step: dict[str, Any]
    ) -> str | None:
        """Press *piece*'s ribbon button, fill the dialog that the button opens, and press OK.

        Return None once CLICK has closed the dialog without an error. Otherwise return why:
        the list lacks the item, or CLICK answered OK with an error box. The runner checks
        the dialog's mode button and fills the fields by WM_SETTEXT. It picks each list's
        item with Up and Down keys (``choose``). If a list lacks the item, the runner presses
        Cancel. After OK, a CLICK error box that the dialog owns is CLICK's answer. The
        runner presses the box's OK and the dialog's Cancel, as in ``try`` (``answer_box``).
        Return and End open no dialog.
        """
        self.wait("the main window alone", [], self.only_main)
        self.command(piece.command)
        if piece.title is None:
            return None
        title = piece.title
        dialog_expect = Expect(DIALOG, "#32770", title, MAIN)
        box_expect = Expect(ANSWER_BOX, "#32770", "CLICK Programming Software", DIALOG)
        expected = [dialog_expect, box_expect]
        dialog = self.wait(
            f"the {title} dialog",
            [dialog_expect],
            lambda f: f[DIALOG] if DIALOG in f and f[DIALOG].enabled else None,
        )
        controls = self.controls(dialog)
        if piece.mode is not None:
            radio = _require(
                _child(controls, cls="Button", id=piece.mode), f"{title}'s button {piece.mode}"
            )
            if self.desktop.button_checked(radio.hwnd) != 1:
                self.send_press(dialog, radio)
                if self.desktop.button_checked(radio.hwnd) != 1:
                    raise Aborted(f"{what}: {title}'s {radio.text!r} is not checked after a press")
        for name, field_id in piece.fields.items():
            edit = _require(
                _child(controls, cls="Edit", id=field_id), f"{title}'s {name} field ({field_id})"
            )
            if self.fill(what, title, name, edit, step[name]) != step[name]:
                raise Aborted(f"{what}: {title}'s {name} field does not read {step[name]!r}")
        for name, list_id in piece.lists.items():
            missing = self.choose(what, dialog, dialog_expect, list_id, step[name])
            if missing is not None:
                self.cancel(dialog, dialog_expect)
                return f"{title}'s {name} list: {missing}"
        self.wait(
            f"the filled {title} dialog alone",
            [dialog_expect],
            lambda f: len(f) == 2 and DIALOG in f and f[DIALOG].enabled,
        )
        self.record(f"{entry['program']}_{entry['index']}_filled".replace(" ", "_"))
        ok = _require(
            _child(self.controls(dialog), cls="Button", id=1, text="OK"), f"{title}'s OK (1)"
        )
        self.press(dialog, ok)

        def answered(found: dict[str, Window]) -> Window | bool | None:
            if ANSWER_BOX in found:
                return found[ANSWER_BOX]
            return DIALOG not in found and self.only_main(found)

        answer = self.wait(f"CLICK's answer to {what}", expected, answered, answering=dialog.hwnd)
        if isinstance(answer, Window):
            self.answer_box(what, entry, dialog, answer, expected)
            return f"CLICK answered OK with {entry['code']} {entry['message']}"
        return None

    def add_subroutine(self, name: str) -> None:
        """Add the subroutine *name* (Program > Add New Subroutine Program) and wait until it shows.

        CLICK shows the new subroutine, with the cursor at 1:1:A.
        """
        self.wait("the main window alone", [], self.only_main)
        self.command(ADD_SUBROUTINE)
        dialog = self.wait(
            NEW_SUBROUTINE.title or "",
            [NEW_SUBROUTINE],
            lambda f: (
                f[NEW_SUBROUTINE.name]
                if NEW_SUBROUTINE.name in f and f[NEW_SUBROUTINE.name].enabled
                else None
            ),
        )
        controls = self.controls(dialog)
        edit = _require(
            _child(controls, cls="Edit", id=SUBROUTINE_NAME_ID),
            f"{dialog.title}'s name field ({SUBROUTINE_NAME_ID})",
        )
        ok = _require(_child(controls, cls="Button", id=1, text="OK"), f"{dialog.title}'s OK (1)")
        what = f"subroutine {name}"
        if self.fill(what, dialog.title, "name", edit, name) != name:
            raise Aborted(f"{what}: {dialog.title}'s name field does not read {name!r}")
        self.press(dialog, ok)
        self.wait(
            f"CLICK to show the subroutine {name}",
            [NEW_SUBROUTINE],
            lambda f: self.only_main(f) and f[MAIN].title.endswith(f"[{name}]"),
        )
        self.log(f"added the subroutine {name}")

    def show_program(self, name: str) -> None:
        """Show the program *name* by WM_MDIACTIVATE to its MDI child, and wake the status bar.

        A live run on 2026-12-05 found that the status bar still showed the cursor of the
        program shown before. It shows this program's cursor once the cursor moves, so the
        runner sends End and then Home.
        """
        assert self.main is not None
        controls = self.desktop.controls(self.main)
        client = _require(
            next((c for c in controls if c.cls == MDI_CLIENT_CLASS), None), "the MDIClient"
        )
        children = [c for c in controls if c.parent == client.hwnd and c.text == name]
        if len(children) != 1:
            raise Aborted(f"{len(children)} MDI children are named {name!r}, not one")
        child = children[0]
        if not self.desktop.mdi_activate(client.hwnd, child.hwnd):
            raise Aborted(f"the MDIClient did not answer WM_MDIACTIVATE for {name!r}")
        self.wait(
            f"CLICK to show {name}",
            [],
            lambda f: (
                self.only_main(f)
                and f[MAIN].title.endswith(f"[{name}]")
                and self.desktop.mdi_active(client.hwnd) == child.hwnd
            ),
        )
        keys: list[str] = []
        self.ladder_key("END", keys)
        self.ladder_key("HOME", keys)
        self.log(f"showing {name}")

    def ladder_key(
        self, name: str, keys: list[str], *, ctrl: bool = False, shift: bool = False
    ) -> Cell:
        """Send the key *name* to the ladder view that CLICK shows, and return the cursor after it.

        With *ctrl*, CLICK reads Ctrl as held down (``Desktop.send_ctrl_key``). With *shift*,
        it reads Shift as held down (``Desktop.send_shift_key``). Give one of them at most.
        *keys* gets the key's name. A box that the key opens stops the run, and the abort dump
        shows it.
        """
        assert self.main is not None
        assert not (ctrl and shift)
        view = self.desktop.ladder_view(self.main)
        key = ("ctrl+" if ctrl else "shift+" if shift else "") + name
        keys.append(key)
        send = self.desktop.send_key
        if ctrl:
            send = self.desktop.send_ctrl_key
        elif shift:
            send = self.desktop.send_shift_key
        if not send(view, _VIRTUAL_KEYS[name]):
            # The key may have opened a box. The wait then stops at it
            self.wait(f"the main window alone after {key}", [], self.only_main)
            raise Aborted(f"the ladder view did not answer {key}")
        return self.settled_cursor()

    def settled_cursor(self) -> Cell:
        """Wait until the main window is alone and the cursor pane has settled. Return the cursor.

        The cursor has settled once the pane has shown the same cell for ``KEY_SETTLE``
        seconds.
        """
        seen: list[Any] = [None, 0.0]

        def settled(found: dict[str, Window]) -> Cell | None:
            if not self.only_main(found):
                seen[0] = None
                return None
            cell, now = self.cursor(), time.monotonic()
            if cell != seen[0]:
                seen[:] = [cell, now]
                return None
            return cell if now - seen[1] >= KEY_SETTLE else None

        return self.wait("the cursor to settle", [], settled)

    def cursor(self) -> Cell:
        """Return the cell that the status bar's cursor pane shows."""
        status = self.read_status_bar()
        text = status.cursor if status is not None else None
        cell = Cell.parse(text)
        if cell is None:
            raise Aborted(f"the status bar shows no cursor ({text!r})")
        return cell

    # -- try: CLICK's instruction dialogs -------------------------------------

    def try_cases(self) -> None:
        """Read the nicknames asked for, check the empty main program, then try each case.

        ``execute`` writes the entries carried from ``--resume``'s run to
        ``DIR/cases.jsonl`` before CLICK starts. Each case that was not carried is then tried
        in the file's order. ``try_case`` writes its line once the answer is known or the case
        stopped the run. With ``--stop-after N`` the run ends cleanly before its (N+1)th case.
        """
        if self.nickname_addresses:
            with self.step("nicknames"):
                self.copy_nicknames()
        with self.step("baseline"):
            baseline = self.check_syntax()
            self.result["baseline_syntax_check"] = baseline
            self.record("baseline")
            if _end_rung(baseline["text"]) != 1:
                raise Aborted(
                    "the empty main program's Syntax Check does not name rung 1 for its missing "
                    "END (C0201). The runner cannot tell whether an instruction was placed. "
                    f"The check reads {baseline['text']!r}."
                )
        with self.step("try"):
            tried = 0
            for number, case in enumerate(self.cases, 1):
                if case.name in self.carried:
                    continue
                if self.s.stop_after is not None and tried >= self.s.stop_after:
                    self.log(f"stopping after {tried} case(s), as --stop-after asks")
                    self.result["stopped_after"] = tried
                    break
                tried += 1
                self.try_case(number, case, baseline)

    def load_resume(self) -> None:
        """Read the entries of ``--resume``'s run from its ``cases.jsonl``.

        Raise Refused if they do not fit the cases file. The last line for a case is its
        entry. Each entry must name a case of the file by its id and ask what that case asks.
        It must also have been tried with ``--wire`` if this run uses it, and without if not.
        If an entry has no outcome and one of its stops has ``crashed``, CLICK exited after
        that case's OK. The entry then gets the outcome ``crashed``. Its ``message`` becomes
        that stop's reason, and its ``out`` becomes the folder of the run that the crash
        stopped. The run carries over an entry that has an outcome, and an entry whose case stopped
        ``MAX_STOPS`` runs, where a stop caused by Ctrl+C does not count. To carry an entry
        over is to copy it into this run and not try its case again. With ``keep``, an
        accepted entry without its save (``kept``) counts as having no outcome. The run tries
        every other case again (a case that stopped a run before CLICK answered it) and keeps
        its ``stops``. If the last line was cut short because the earlier run's process ended
        while writing it, the method leaves that line out.
        """
        assert self.s.resume is not None
        path = self.s.resume / CASES_LOG
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise Refused(f"cannot read {path} to resume from: {exc}") from exc
        by_id = {case.name: (number, case) for number, case in enumerate(self.cases, 1)}
        last: dict[str, dict[str, Any]] = {}
        for line_number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except ValueError as exc:
                if line_number == len(lines):
                    self.log(f"{path} line {line_number} is cut short. The runner leaves it out.")
                    continue
                raise Refused(f"{path} line {line_number} is not JSON: {exc}") from exc
            case_id = entry.get("id") if isinstance(entry, dict) else None
            if case_id not in by_id:
                raise Refused(
                    f"{path} line {line_number}: case {case_id!r} is not in {self.s.cases}"
                )
            asks = by_id[case_id][1].asks()
            if {key: entry.get(key, _ASKED_BEFORE.get(key)) for key in asks} != asks:
                raise Refused(
                    f"{path} line {line_number}: case {case_id!r} does not ask the same as in "
                    f"{self.s.cases}"
                )
            if entry.get("wired", False) != self.s.wire:
                raise Refused(
                    f"{path} line {line_number}: case {case_id!r} was tried "
                    f"{'with' if entry.get('wired') else 'without'} --wire there"
                )
            last[case_id] = entry
        for case_id, entry in last.items():
            entry["index"] = by_id[case_id][0]
            stops = list(entry.get("stops", []))
            counted = [stop for stop in stops if not stop.get("interrupted")]
            crash = next((stop for stop in reversed(stops) if stop.get("crashed")), None)
            if entry.get("outcome") is None and crash is not None:
                entry.update(outcome="crashed", message=crash["reason"], out=crash["out"])
                self.log(
                    f"case {entry['index']} ({case_id}) crashed CLICK in {crash['out']}. "
                    "The runner records it as crashed and does not try it again."
                )
            answered = entry.get("outcome") is not None
            if answered and self.s.keep and entry["outcome"] == "accepted":
                answered = entry.get("kept") is not None
            if answered or len(counted) >= MAX_STOPS:
                self.carried[case_id] = entry
            else:
                self.earlier_stops[case_id] = stops
                self.retried[case_id] = entry
        self.log(
            f"resuming from {self.s.resume}: {len(self.carried)} case(s) carried, "
            f"{len(self.earlier_stops)} to try again"
        )

    def write_carried(self) -> None:
        """Write the carried entries into the result and ``DIR/cases.jsonl``, in the file's order.

        Also write the entries to try again into ``cases.jsonl`` with their stops, so that a
        run that ends before it tries them still keeps their stops. A case that is tried
        writes its own line after them. The method creates the file even when there is
        nothing to write, so that a run stopped before its first case can be resumed.
        """
        path = self.s.out / CASES_LOG
        path.touch()
        self.result["files"]["cases"] = path
        for entry in sorted(self.carried.values(), key=lambda e: e["index"]):
            self.result["cases"].append(entry)
            self.write_case(entry)
        for entry in sorted(self.retried.values(), key=lambda e: e["index"]):
            self.write_case({**entry, "outcome": None})
        self.result["carried"] = len(self.carried)

    def write_case(self, entry: dict[str, Any]) -> None:
        """Append *entry* to ``DIR/cases.jsonl`` as one line, and flush it to disk."""
        path = self.s.out / CASES_LOG
        self.result["files"]["cases"] = path
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, default=_json_default) + "\n")
            file.flush()
            os.fsync(file.fileno())

    def copy_nicknames(self) -> None:
        """Copy the new project's SC_.mdb into DIR and read the nicknames asked for from the copy.

        The runner never opens CLICK's own file. It only copies it, and opens the copy.
        """
        assert self.main is not None
        mdb = self.desktop.temp_dir(self.main) / "SC_.mdb"
        if not mdb.is_file():
            raise Aborted(f"CLICK's SC_.mdb is not at {mdb}")
        copy = Path(shutil.copy2(mdb, self.s.out / "SC_.mdb"))
        self.result["files"]["mdb"] = copy
        names = self.read_nicknames(copy, self.nickname_addresses)
        self.result["nicknames"] = names
        for address in self.nickname_addresses:
            name = names.get(address)
            self.log(f"{address}: {'no row' if name is None else repr(name)}")

    def try_case(self, number: int, case: Case, baseline: dict[str, Any]) -> None:
        """Try *case* (``ask``) and write its entry to ``DIR/cases.jsonl`` however that ends.

        The case's entry in ``cases`` has these keys. ``index`` is its number in the file and
        ``id`` is its ``case``. Then come the keys for what it asks (row, case, instruction,
        mode, fields, choices, options). ``wired`` says whether it was tried with ``--wire``.
        ``outcome`` is ``accepted``, ``refused``, ``not_taken`` or ``other``. Only
        ``load_resume`` gives a case the outcome ``crashed``. ``code`` and
        ``message`` come from the box. An accepted case has them only if CLICK showed a box
        and closed the dialog along with it. For a ``not_taken`` case, ``message`` says why
        the case was not taken. ``limits`` holds each field's EM_GETLIMITTEXT. ``read_back``
        holds the text of each filled field, read back before OK. With
        ``reads_every_field``, it also holds the text of every other open field.
        ``controls`` holds each visible Button, Static and Edit of the dialog as OK or Cancel
        found it, with ``id``, ``cls``, ``text``, ``enabled``, and ``checked`` for a Button or
        ``edit_text`` for an Edit. A group box is a Button of id -1 whose text is its
        section's label. ``syntax_check`` is set once the dialog closed. It holds the text,
        the counts, and the ``lines`` whose code the empty program's check did not report.
        With ``keep``, ``kept`` describes an accepted case's save (see ``keep_case``). It is
        None otherwise. ``seconds`` is how long the case took. ``out`` is the run it was
        tried in.
        ``stops`` lists each run that the case stopped. Each stop has that run's ``out`` and
        ``reason``. A stop that Ctrl+C caused also has ``interrupted``. If CLICK exited after
        the dialog's OK and before it answered, the stop also has ``crashed``. If the case had an
        answer other than ``other`` when it stopped, the stop holds that answer as its own
        ``outcome``, and the case's ``outcome`` is None. A case that stops the run is the
        result's ``stopped_at``.
        """
        entry: dict[str, Any] = {
            "index": number,
            "id": case.name,
            **case.asks(),
            "wired": self.s.wire,
            "outcome": None,
            "code": None,
            "message": None,
            "limits": None,
            "read_back": None,
            "controls": None,
            "syntax_check": None,
            "kept": None,
            "seconds": None,
            "out": self.s.out,
            "stops": list(self.earlier_stops.get(case.name, [])),
        }
        self.result["cases"].append(entry)
        began = time.monotonic()
        try:
            self.ask(number, case, entry, baseline)
        except BaseException as exc:
            interrupted = isinstance(exc, KeyboardInterrupt)
            if interrupted:
                reason = "interrupted (Ctrl+C)"
            elif isinstance(exc, Aborted):
                reason = str(exc)
            else:
                reason = f"{type(exc).__name__}: {exc}"
            stop: dict[str, Any] = {"out": self.s.out, "reason": reason}
            if interrupted:
                stop["interrupted"] = True
            if isinstance(exc, CaseCrashed):
                stop["crashed"] = True
            # If the run stopped after CLICK answered (Delete or a save failed), the answer
            # moves into the stop and the case is left without an outcome, so that --resume
            # tries it again. An ``other`` answer is itself what stopped the run, so it stays
            if entry["outcome"] not in (None, "other"):
                stop["outcome"] = entry["outcome"]
                entry["outcome"] = None
            entry["stops"].append(stop)
            self.result["stopped_at"] = {"index": number, "id": case.name}
            raise
        finally:
            entry["seconds"] = round(time.monotonic() - began, 3)
            self.write_case(entry)

    def ask(self, number: int, case: Case, entry: dict[str, Any], baseline: dict[str, Any]) -> None:
        """Try *case* in a rung of its own and record CLICK's answer in *entry* (``answer``).

        With ``wire``, the runner places an output instruction behind a contact
        (``WIRE_CONTACT``, by its own dialog). Once CLICK has answered the case, whatever it
        answered, the runner removes the rung that the contact starts (``clear_rung``). A case
        that stops the run leaves the rung, and CLICK is ended. A contact instruction gets its
        coil once its dialog closes (``placed``).
        """
        instruction = INSTRUCTIONS[case.instruction]
        what = f"case {number} ({case.row} {case.name})"
        label = f"case{number:02d}"
        behind = self.s.wire and instruction.kind == OUTPUT
        if behind:
            self.place_wired(what, label, WIRE_CONTACT_DIALOG, WIRE_CONTACT, CONTACT_CURSOR)
        self.answer(what, label, case, instruction, entry, baseline)
        if behind and entry["outcome"] in ("refused", "not_taken"):
            self.clear_rung(what, baseline)

    def answer(
        self,
        what: str,
        label: str,
        case: Case,
        instruction: Instruction,
        entry: dict[str, Any],
        baseline: dict[str, Any],
    ) -> None:
        """Open *case*'s dialog, fill it, press OK and record CLICK's answer in *entry*.

        The runner presses the mode before the fields, or after them with
        ``mode_after_fields``. In that case, the message about a field closed for entry
        names the mode that the dialog opened in. The runner sets the options once the
        fields are filled, those wanted checked (1) before those wanted unchecked (0). It
        looks at the fields again only when an option or the mode was pressed after the
        fields. Such a press may open a field that the case asks for, and the runner fills
        that field then. It reads each option that it set again before OK.

        If any of these is true, the runner closes the dialog by its Cancel without pressing
        OK, and the case becomes ``not_taken``:

        - a field, list, mode or option is closed for entry (hidden or disabled);
        - no option button shows the label that the case names, or more than one visible
          one does;
        - the case asks for a checked radio button to be unchecked;
        - a field, list or option reads back something other than what the case asked for;
        - a list lacks the item that the case asked for;
        - the case names a field that no control holds (``no_control``, a Drum's pattern),
          or a field that has no control in the case's mode;
        - a read-only field does not read what the case names;
        - the case gives an IP address control a text that is not four numbers from 0 to 255.

        The runner picks the items of the lists in the order of the instruction's ``lists``.
        It never sets a read-only field. It reads each one back while it shows.

        The run stops (``Aborted``) if CLICK does not answer for a field, or if an option
        does not read as asked after ``OPTION_PRESSES`` presses. A closed dialog is
        ``accepted`` only when its Syntax Check names rung 2 for the missing END, as it does
        when an instruction sits in rung 1 (``placed``). Otherwise the case is ``other`` and
        the run stops.
        """
        title = instruction.title
        detail = " ".join(
            str(part)
            for part in (case.mode, case.choices, case.fields, case.options)
            if part is not None and part != {}
        )
        self.log(f"{what}: {title} {detail}")
        dialog_expect = Expect(DIALOG, "#32770", title, MAIN)
        box_expect = Expect(ANSWER_BOX, "#32770", "CLICK Programming Software", DIALOG)
        expected = [dialog_expect, box_expect]

        self.wait("the main window alone", [], self.only_main)
        self.command(instruction.command)
        dialog = self.wait(
            f"the {title} dialog",
            [dialog_expect],
            lambda f: f[DIALOG] if DIALOG in f and f[DIALOG].enabled else None,
        )
        self.check_opening(what, instruction, dialog)
        # The mode that the fields are filled in. With ``mode_after_fields`` it is the mode
        # the dialog opened in
        mode = case.mode
        if case.mode is not None and instruction.mode_after_fields:
            mode = self.checked_mode(dialog, instruction)
        elif case.mode is not None:
            # Math empties its fields on a type click, so the mode is pressed before the
            # fields are filled
            self.press_mode(what, dialog, dialog_expect, instruction, case.mode)
        in_mode = f" in {mode} mode" if mode else ""
        # Pick in the instruction's order, because a pick may set a later list again (Send's
        # Com Port sets its Function Code)
        for name, list_id in instruction.lists.items():
            if name not in case.choices:
                continue
            missing = self.choose(what, dialog, dialog_expect, list_id, case.choices[name])
            if missing is not None:
                if missing == _CLOSED:
                    message = f"list {name} is closed for entry{in_mode}"
                else:
                    message = f"{name}: {missing}"
                self.not_taken(what, dialog, dialog_expect, entry, message)
                return
        if instruction.lists:
            entry["lists"] = {"picked": self.list_states(dialog, instruction)}
        # Collect why a field, the mode pressed after the fields, or an option cannot be set.
        # The filled fields may close the mode or an option
        shut: list[str] = []
        settable = instruction.fields_in(case.mode)
        wanted = [name for name in case.fields if name in settable]
        uncontrolled: dict[str, list[str]] = {}
        for name in case.fields:
            if name in instruction.no_control:
                uncontrolled.setdefault(instruction.no_control[name], []).append(name)
        shut += [f"{reason}: {', '.join(names)}" for reason, names in uncontrolled.items()]
        absent = [
            name
            for name in case.fields
            if name not in settable
            and name not in instruction.read_only
            and name not in instruction.no_control
        ]
        if absent:
            shut.append(f"these fields have no control in {case.mode} mode: {', '.join(absent)}")
        names = list(settable) if instruction.reads_every_field else list(wanted)
        names += list(instruction.read_only)
        fields = self.field_controls(dialog, instruction, names, case.mode)
        entry["limits"] = {
            name: self.desktop.edit_limit(c.hwnd)
            for name, c in fields.items()
            if c.cls != IP_ADDRESS_CLASS
        }
        closed = [name for name in wanted if not (fields[name].visible and fields[name].enabled)]
        typed: dict[str, str] = {}

        def fill(name: str) -> None:
            # Set the field *name* to the case's text, unless its control cannot take the text
            text = case.fields[name]
            if fields[name].cls == IP_ADDRESS_CLASS and _ip_numbers(text) is None:
                shut.append(
                    f"{name} {text!r} is not four numbers from 0 to 255, and an IP address "
                    "control takes nothing else"
                )
                return
            typed[name] = self.fill(what, title, name, fields[name], text)

        for name in wanted:
            if name not in closed:
                fill(name)
        pressed = False
        if case.mode is not None and instruction.mode_after_fields:
            radio = self.mode_button(dialog, instruction, case.mode)
            if radio.visible and radio.enabled:
                pressed = self.press_mode(what, dialog, dialog_expect, instruction, case.mode)
                in_mode = f" in {case.mode} mode"
            else:
                shut.append(f"mode {case.mode} is closed for entry")
        options: dict[str, tuple[Control, int]] = {}
        # Set the options wanted checked (1) first. Pressing a radio button unchecks its pair.
        # So when the case wants one button of a pair checked and the other unchecked, both
        # read as asked, in whichever order the case lists them
        for key, state in sorted(case.options.items(), key=lambda item: -item[1]):
            option = self.set_option(what, dialog, dialog_expect, instruction, key, state)
            pressed |= option.pressed
            if option.problem is not None:
                shut.append(option.problem)
            elif option.button is not None:
                options[key] = (option.button, state)
        # Fill a field that a press after the fields (an option, the mode) has opened
        if pressed:
            fields = self.field_controls(dialog, instruction, names, case.mode)
            for name in list(closed):
                if fields[name].visible and fields[name].enabled:
                    self.log(f"{what}: {title}'s {name} field opened after a press. Filling it.")
                    fill(name)
                    closed.remove(name)
        # Check that each option still reads as asked, because a later option or field may
        # change it
        controls = {c.id: c for c in self.controls(dialog)}
        for button, state in options.values():
            now = controls.get(button.id)
            name = f"option {button.text!r} ({button.id})"
            if now is None or not (now.visible and now.enabled):
                shut.append(f"{name} is closed for entry once the dialog is filled")
            elif (got := self.desktop.button_checked(button.hwnd)) != state:
                shut.append(f"{name} reads {got} once the dialog was filled, not {state}")
        # A filled field may change a list or the mode that was set before it
        shut += self.check_lists(what, dialog, dialog_expect, instruction, case, entry)
        if case.mode is not None and not instruction.mode_after_fields:
            checked = self.checked_mode(dialog, instruction)
            if checked != case.mode:
                shut.append(
                    f"mode {case.mode} is not checked once the fields are filled. The dialog "
                    f"shows mode {checked}"
                )
        # Read the fields as OK will find them. Read each read-only field that shows. With
        # ``reads_every_field``, read every open field
        read = [
            name
            for name, c in fields.items()
            if name in typed
            or (name in instruction.read_only and c.visible)
            or (name not in case.fields and c.visible and c.enabled)
        ]
        entry["read_back"] = {
            name: self.read_field(what, title, name, fields[name]) for name in read
        }
        off = [
            name
            for name, text in typed.items()
            if text != case.fields[name] or entry["read_back"][name] != case.fields[name]
        ]
        # A read-only field that the case names must read what the case names. The runner
        # never sets it
        for name in instruction.read_only:
            if name not in case.fields:
                continue
            if name not in entry["read_back"]:
                closed.append(name)
            elif (got := entry["read_back"][name]) != case.fields[name]:
                shut.append(f"{name} is read-only, and CLICK filled it with {got!r}")
        filled_by_click = [name for name in instruction.read_only if name in case.fields]
        if filled_by_click:
            entry["filled_by_click"] = filled_by_click
        # If CLICK showed a box while the fields were filled, the run aborts here. The box is
        # then not mistaken for CLICK's answer to OK
        self.wait(
            f"the filled {title} dialog alone",
            [dialog_expect],
            lambda f: len(f) == 2 and DIALOG in f and f[DIALOG].enabled,
        )
        self.record(f"{label}_filled")
        if closed or shut or off:
            told = []
            if closed:
                told.append(f"these fields are closed for entry{in_mode}: {', '.join(closed)}")
            told += shut
            if off:
                told.append(f"these read back other than the case asked: {', '.join(off)}")
            self.log(f"{what}: read back {entry['read_back']!r}")
            self.not_taken(what, dialog, dialog_expect, entry, ". ".join(told))
            return
        ok = _require(
            _child(self.controls(dialog), cls="Button", id=1, text="OK"), f"{title}'s OK (1)"
        )
        entry["controls"] = self.visible_controls(dialog)
        self.press(dialog, ok)

        def answered(found: dict[str, Window]) -> Window | bool | None:
            if ANSWER_BOX in found:
                return found[ANSWER_BOX]
            return DIALOG not in found and self.only_main(found)

        try:
            answer = self.wait(
                f"CLICK's answer to {what}", expected, answered, answering=dialog.hwnd
            )
        except ClickExited as exc:
            raise CaseCrashed(str(exc)) from exc
        self.record(f"{label}_answer")
        if isinstance(answer, Window) and not self.answer_box(
            what, entry, dialog, answer, expected
        ):
            entry["outcome"] = "refused"
        else:
            self.placed(what, label, entry, baseline, instruction)

    def check_opening(self, what: str, instruction: Instruction, dialog: Window) -> None:
        """Abort unless *dialog* opened in the state that *instruction* expects.

        *instruction*'s ``opens_with`` and ``opens_listing`` give that state.
        """
        title = instruction.title
        controls = self.controls(dialog)
        for button_id, state in instruction.opens_with.items():
            button = _require(
                _child(controls, cls="Button", id=button_id), f"{title}'s button {button_id}"
            )
            if self.desktop.button_checked(button.hwnd) != state:
                raise Aborted(
                    f"{what}: {title}'s {button.text or 'button'} ({button_id}) is "
                    f"{'not ' if state else ''}checked as the dialog opens"
                )
        for list_id, item in instruction.opens_listing.items():
            shown = self.list_item(dialog, list_id)
            if shown != item:
                raise Aborted(
                    f"{what}: {title}'s list {list_id} shows {shown!r} as the dialog opens, "
                    f"not {item!r}"
                )

    def field_controls(
        self, dialog: Window, instruction: Instruction, names: list[str], mode: str | None = None
    ) -> dict[str, Control]:
        """Return the controls of *dialog*'s fields *names* in *mode*, as they are now.

        A field's control is an edit, or an IP address control. The four Edits inside an IP
        address control have its id, and they are not fields.
        """
        controls = self.controls(dialog)
        inside = {c.hwnd for c in controls if c.cls == IP_ADDRESS_CLASS}
        ids = {**instruction.fields_in(mode), **instruction.read_only}
        found = {}
        for name in names:
            field_id = ids[name]
            found[name] = _require(
                next(
                    (
                        c
                        for c in controls
                        if c.id == field_id and c.cls in _FIELD_CLASSES and c.parent not in inside
                    ),
                    None,
                ),
                f"{instruction.title}'s {name} field ({field_id})",
            )
        return found

    def fill(self, what: str, title: str, name: str, control: Control, text: str) -> str:
        """Set *title*'s field *name* to *text*. Return the text it then reads.

        The runner sets an edit by WM_SETTEXT, and an IP address control by
        ``Desktop.set_ip_address``. *text* for an IP address control must be four numbers
        from 0 to 255, joined by dots.
        """
        if control.cls == IP_ADDRESS_CLASS:
            numbers = _ip_numbers(text)
            if numbers is None:
                raise ValueError(f"not an IP address: {text!r}")
            answered = self.desktop.set_ip_address(control.hwnd, numbers)
        else:
            answered = self.desktop.set_text(control.hwnd, text)
        if not answered:
            raise Aborted(f"{what}: CLICK did not answer setting {title}'s {name} field")
        return self.read_field(what, title, name, control)

    def mode_button(self, dialog: Window, instruction: Instruction, mode: str) -> Control:
        """Return *dialog*'s radio button for *mode*, as it is now."""
        return _require(
            _child(self.controls(dialog), cls="Button", id=instruction.modes[mode]),
            f"{instruction.title}'s {mode} button ({instruction.modes[mode]})",
        )

    def checked_mode(self, dialog: Window, instruction: Instruction) -> str | None:
        """Return the mode whose radio button *dialog* has checked now, or None."""
        controls = self.controls(dialog)
        for mode, button_id in instruction.modes.items():
            radio = _child(controls, cls="Button", id=button_id)
            if radio is not None and self.desktop.button_checked(radio.hwnd) == 1:
                return mode
        return None

    def press_mode(
        self, what: str, dialog: Window, expect: Expect, instruction: Instruction, mode: str
    ) -> bool:
        """Check *mode*'s radio button unless it is checked already. Return whether it pressed.

        The runner posts BM_CLICK. Math empties its fields on a type click even on the type
        already checked, so the runner does not press a button that is already checked.
        """
        title = instruction.title
        radio = self.mode_button(dialog, instruction, mode)
        if self.desktop.button_checked(radio.hwnd) == 1:
            return False
        self.press(dialog, radio)
        self.wait(
            f"{title}'s {mode} button to be checked",
            [expect],
            lambda f: self.desktop.button_checked(radio.hwnd) == 1,
        )
        # Its click is handled in full once the dialog's thread answers again
        if not self.desktop.idle(dialog.hwnd, self.s.timeout):
            raise Aborted(f"{what}: the {title} dialog stopped answering")
        return True

    def set_option(
        self,
        what: str,
        dialog: Window,
        expect: Expect,
        instruction: Instruction,
        key: str,
        state: int,
    ) -> OptionSet:
        """Set the option button *key* to *state*.

        *key* is the button's id, the name of its flag, or the label that it shows now.

        The runner looks only at the buttons that *instruction* lists as its ``options``. Of
        those that show the label, it looks at the visible one. The result names the button,
        says whether it was pressed, and says why the button cannot be set, if it cannot. The
        reasons are: no button shows the label; more than one visible button does (never seen
        in CLICK, and the runner does not pick one); the button is closed (hidden or
        disabled); or it is a radio button asked for 0 while checked (a press never unchecks
        one). The runner reads the button's state before each press (BM_CLICK, posted). It
        gives each press ``OPTION_WAIT`` seconds to show *state*. If the button does not read
        *state* after ``OPTION_PRESSES`` presses, the run stops.
        """
        title = instruction.title
        buttons = [
            c for c in self.controls(dialog) if c.cls == "Button" and c.id in instruction.options
        ]
        if _is_id(key) or key in instruction.flags:
            (button_id,) = instruction.option_ids(key)
            found = [c for c in buttons if c.id == button_id]
            if not found:
                raise Aborted(f"{what}: {title}'s option button {button_id} not found")
        else:
            found = [c for c in buttons if c.text == key]
            if not found:
                return OptionSet(None, False, f"no option button shows {key!r}")
        shown = [c for c in found if c.visible]
        if len(shown) > 1:
            ids = ", ".join(str(c.id) for c in shown)
            return OptionSet(None, False, f"option buttons {ids} all show {key!r}")
        button = shown[0] if shown else found[0]
        name = f"option {button.text!r} ({button.id})"
        if not (button.visible and button.enabled):
            return OptionSet(button, False, f"{name} is closed for entry")
        presses = 0
        while (checked := self.desktop.button_checked(button.hwnd)) != state:
            if state == 0 and checked == 1 and button.id in instruction.option_radios:
                return OptionSet(
                    button,
                    False,
                    f"{name} is a checked radio button, and a press cannot uncheck it",
                )
            if presses == OPTION_PRESSES:
                raise Aborted(
                    f"{what}: {title}'s {name} does not read {state} after {presses} presses"
                )
            self.press(dialog, button)
            presses += 1
            deadline = time.monotonic() + OPTION_WAIT

            def reads(found: dict[str, Window], deadline: float = deadline) -> str | None:
                if self.desktop.button_checked(button.hwnd) == state and self.desktop.idle(
                    dialog.hwnd, IDLE_TIMEOUT
                ):
                    return "set"
                return "late" if time.monotonic() > deadline else None

            got = self.wait(
                f"{title}'s {name} to read {state}",
                [expect],
                reads,
                timeout=OPTION_WAIT + self.s.timeout,
            )
            if got == "late":
                self.log(f"{what}: {name} does not read {state} {OPTION_WAIT:g} s after a press")
        if presses:
            self.log(f"{what}: {name} reads {state} after {presses} press(es)")
        return OptionSet(button, presses > 0, None)

    def visible_controls(self, dialog: Window) -> list[dict[str, Any]]:
        """Return each visible Button, Static and Edit of *dialog*, whatever its id.

        Each is a row with ``id``, ``cls``, ``text``, ``enabled``, and ``checked`` (a Button)
        or ``edit_text`` (an Edit). A group box is a Button of id -1 whose text is its
        section's label.
        """
        rows = []
        for control in self.controls(dialog):
            if not control.visible or control.cls not in ("Button", "Static", "Edit"):
                continue
            row: dict[str, Any] = {
                "id": control.id,
                "cls": control.cls,
                "text": control.text,
                "enabled": control.enabled,
            }
            if control.cls == "Button":
                row["checked"] = self.desktop.button_checked(control.hwnd)
            if control.cls == "Edit":
                row["edit_text"] = self.desktop.read_text(control.hwnd)
            rows.append(row)
        return rows

    def place_wired(
        self,
        what: str,
        label: str,
        instruction: Instruction,
        address: str,
        cursor: str | None = None,
    ) -> None:
        """Place the contact or coil that ``--wire`` adds to a case's rung, at the cursor.

        *instruction* is the contact's or the coil's dialog, and *address* goes in its
        address field. The dialog must open as ``check_opening`` expects, and its address
        field must read *address* back. Once OK has closed the dialog, the status bar must
        show the cursor at *cursor* (when given), if the bar can be read. A CLICK error box
        stops the run.
        """
        title = instruction.title
        expect = Expect(DIALOG, "#32770", title, MAIN)
        self.wait("the main window alone", [], self.only_main)
        self.command(instruction.command)
        dialog = self.wait(
            f"the {title} dialog",
            [expect],
            lambda f: f[DIALOG] if DIALOG in f and f[DIALOG].enabled else None,
        )
        self.check_opening(what, instruction, dialog)
        controls = self.controls(dialog)
        field_id = instruction.fields["address"]
        edit = _require(
            _child(controls, cls="Edit", id=field_id), f"{title}'s address field ({field_id})"
        )
        shown = self.fill(what, title, "address", edit, address)
        if shown != address:
            raise Aborted(f"{what}: {title}'s address field reads {shown!r}, not {address!r}")
        self.wait(
            f"the filled {title} dialog alone",
            [expect],
            lambda f: len(f) == 2 and DIALOG in f and f[DIALOG].enabled,
        )
        ok = _require(_child(controls, cls="Button", id=1, text="OK"), f"{title}'s OK (1)")
        self.press(dialog, ok)

        def done(found: dict[str, Window]) -> bool:
            if not self.only_main(found):
                return False
            status = None if cursor is None else self.read_status_bar()
            return status is None or status.cursor == cursor

        at = f", the cursor at {cursor}" if cursor else ""
        self.wait(f"{title} {address} placed{at}", [expect], done)
        self.log(f"{what}: {title} {address} placed")
        self.record(f"{label}_{'contact' if instruction.kind == CONTACT else 'coil'}")

    def select_rung(self, why: str) -> None:
        """Select rung 1 by posting a click on its number in the ladder view (``RUNG1_POINT``).

        Wait until the main window is alone and, if the status bar can be read, shows the
        cursor at ``RUNG1_CURSOR``.
        """
        assert self.main is not None
        self.wait("the main window alone", [], self.only_main)
        try:
            view = self.desktop.click_ladder(self.main, *RUNG1_POINT)
        except LadderViewError as exc:
            raise Aborted(f"cannot select rung 1 for {why}: {exc}") from exc
        self.log(f"click at {RUNG1_POINT} in the ladder view ({view}) for {why}")

        def selected(found: dict[str, Window]) -> bool:
            if not self.only_main(found):
                return False
            status = self.read_status_bar()
            return status is None or status.cursor == RUNG1_CURSOR

        self.wait(f"rung 1 selected (the cursor at {RUNG1_CURSOR}) for {why}", [], selected)

    def clear_rung(self, what: str, baseline: dict[str, Any]) -> None:
        """Remove what the case *what* left in rung 1, and check that the program is empty.

        Edit > Delete removes what is under the cursor. That is an output instruction,
        because CLICK leaves the cursor there once it has placed one. With ``wire``, the
        runner selects rung 1 first (``select_rung``), so Delete removes the whole rung.
        Nothing outside the ladder view shows that Delete worked. The status bar, the title
        and the main window's controls stay as they were. So the proof is the next Syntax
        Check, which must read as the empty program's did, except for the project's name (a
        save renames the project).
        """
        if self.s.wire:
            self.select_rung(f"Delete after {what}")
        self.command(DELETE)
        self.wait(f"Delete after {what}", [], self.only_main)
        cleared = self.check_syntax()
        if _unnamed(cleared) != _unnamed(baseline):
            raise Aborted(
                f"after {what}, Delete did not leave the main program empty. Its Syntax "
                f"Check reads {cleared['text']!r}. The empty program's reads {baseline['text']!r}."
            )

    def read_field(self, what: str, title: str, name: str, control: Control) -> str:
        """Return the text of *title*'s field *name*.

        The runner reads an IP address control by ``Desktop.ip_address`` and an edit by
        WM_GETTEXT. Raise Aborted if CLICK does not answer. A stalled CLICK says nothing
        about what the dialog accepts, so the case cannot count it as an answer.
        """
        if control.cls == IP_ADDRESS_CLASS:
            text = self.desktop.ip_address(control.hwnd)
        else:
            text = self.desktop.read_text(control.hwnd)
        if text is None:
            raise Aborted(f"{what}: CLICK did not answer reading {title}'s {name} field")
        return text

    def not_taken(
        self, what: str, dialog: Window, expect: Expect, entry: dict[str, Any], message: str
    ) -> None:
        """Close *dialog* by its Cancel, then make the case ``not_taken`` with *message*.

        The answer is set only once the dialog is closed. The case's ``controls`` are read as
        Cancel finds them.
        """
        entry["controls"] = self.visible_controls(dialog)
        self.cancel(dialog, expect)
        entry.update(outcome="not_taken", message=message)
        self.log(f"{what}: not taken: {message}")

    def list_item(self, dialog: Window, list_id: int) -> str | None:
        """Return the item that the ComboBox *list_id* of *dialog* shows, or None."""
        combo = _require(
            _child(self.controls(dialog), cls="ComboBox", id=list_id),
            f"{dialog.title}'s list {list_id}",
        )
        read = self.desktop.combo_box(combo.hwnd)
        if read is None:
            raise Aborted(f"{dialog.title}'s list {list_id} does not answer")
        items, selected = read
        return items[selected] if 0 <= selected < len(items) else None

    def list_states(self, dialog: Window, instruction: Instruction) -> dict[str, dict[str, Any]]:
        """Return the state of each of *instruction*'s lists in *dialog*, by the list's name.

        A state holds the list's ``items``, its ``selected`` index (-1 for none) and whether
        it is ``visible`` and ``enabled``.
        """
        controls = self.controls(dialog)
        states = {}
        for name, list_id in instruction.lists.items():
            combo = _require(
                _child(controls, cls="ComboBox", id=list_id), f"{dialog.title}'s list {list_id}"
            )
            read = self.desktop.combo_box(combo.hwnd)
            if read is None:
                raise Aborted(f"{dialog.title}'s list {list_id} does not answer")
            items, selected = read
            states[name] = {
                "items": items,
                "selected": selected,
                "visible": combo.visible,
                "enabled": combo.enabled,
            }
        return states

    def check_lists(
        self,
        what: str,
        dialog: Window,
        expect: Expect,
        instruction: Instruction,
        case: Case,
        entry: dict[str, Any],
    ) -> list[str]:
        """Pick again each list that no longer shows the case's item. Return why any differs.

        The runner picks the case's item again once, in the order of the instruction's
        lists, and then reads the list once more. It records the lists' states in the case's
        ``lists``, under ``filled`` before it picks again and under ``picked_again`` after.
        If a list that the case chooses is hidden or disabled, it is closed for entry, and
        the runner does not pick in it. A list that the case does not choose must still show
        the item that it showed after the picks (``picked``). The runner's own picks may have
        set it, and its item then is CLICK's default for the case. The runner does not pick
        in that list.
        """
        if not instruction.lists:
            return []
        problems: list[str] = []
        picked = entry["lists"]["picked"]
        states = self.list_states(dialog, instruction)
        entry["lists"]["filled"] = states
        again = False
        for name, list_id in instruction.lists.items():
            state = states[name]
            items, selected = state["items"], state["selected"]
            shown = items[selected] if 0 <= selected < len(items) else None
            if name not in case.choices:
                before = picked[name]
                if (before["items"], before["selected"]) != (items, selected):
                    was = before["items"][before["selected"]] if before["selected"] >= 0 else None
                    problems.append(
                        f"list {name} shows {shown!r} once the fields are filled. It showed "
                        f"{was!r} after the picks, and the case does not choose it"
                    )
                continue
            item = case.choices[name]
            if not (state["visible"] and state["enabled"]):
                problems.append(f"list {name} is closed for entry once the fields are filled")
                continue
            if shown == item:
                continue
            self.log(
                f"{what}: {dialog.title}'s list {list_id} shows {shown!r} once the fields are "
                f"filled. Picking {item!r} again."
            )
            again = True
            missing = self.choose(what, dialog, expect, list_id, item, confirm=False)
            if missing is not None:
                problems.append(f"{name}: {missing}")
            elif (got := self.list_item(dialog, list_id)) != item:
                problems.append(
                    f"list {name} shows {got!r} once the fields are filled, and again after "
                    f"the runner picked {item!r} once more"
                )
            # The pick may set a later list again (Send's Com Port sets its Function Code)
            states = self.list_states(dialog, instruction)
        if again:
            entry["lists"]["picked_again"] = states
        return problems

    def choose(
        self,
        what: str,
        dialog: Window,
        expect: Expect,
        list_id: int,
        item: str,
        *,
        confirm: bool = True,
    ) -> str | None:
        """Pick *item* in the drop-down list *list_id* with Up and Down keys.

        Return None once it is picked. Otherwise return why it cannot be: ``_CLOSED`` for a
        list not open for entry (hidden or disabled), else a text saying that the list has no
        such item. The runner sends each key to the list control only (WM_KEYDOWN, WM_KEYUP),
        as ``picker`` sends its keys. Each key moves the selection one item. The list then
        notifies the dialog itself, as it does when a user picks an item. If the list shows
        no item, the runner sends Home first. The runner then waits until the list shows
        *item*. With *confirm* off, it waits only until the dialog is idle, and the caller
        reads the list.
        """
        combo = _require(
            _child(self.controls(dialog), cls="ComboBox", id=list_id),
            f"{dialog.title}'s list {list_id}",
        )
        if not (combo.visible and combo.enabled):
            return _CLOSED
        read = self.desktop.combo_box(combo.hwnd)
        if read is None:
            raise Aborted(f"{dialog.title}'s list {list_id} does not answer")
        items, selected = read
        if item not in items:
            return f"the list has no item {item!r} (its items: {items!r})"
        target = items.index(item)
        keys = []
        if selected < 0:
            keys.append(_VIRTUAL_KEYS["HOME"])
            selected = 0
        step = _VIRTUAL_KEYS["DOWN" if target > selected else "UP"]
        keys += [step] * abs(target - selected)
        for vk in keys:
            if not self.desktop.send_key(combo.hwnd, vk):
                raise Aborted(f"{what}: {dialog.title}'s list {list_id} did not answer a key")
        self.wait(
            f"{dialog.title}'s list {list_id} to show {item!r}"
            if confirm
            else f"{dialog.title} to be idle after a pick in its list {list_id}",
            [expect],
            lambda f: (
                len(f) == 2
                and DIALOG in f
                and f[DIALOG].enabled
                and (not confirm or self.list_item(dialog, list_id) == item)
                and self.desktop.idle(dialog.hwnd, IDLE_TIMEOUT)
            ),
        )
        if confirm:
            self.log(f"{what}: {dialog.title}'s list {list_id} shows {item!r}")
        return None

    def cancel(self, dialog: Window, expect: Expect) -> None:
        """Close the instruction *dialog* by its Cancel and wait for the main window alone."""
        cancel = _require(
            _child(self.controls(dialog), cls="Button", id=2, text="Cancel"),
            f"{dialog.title}'s Cancel (2)",
        )
        self.press(dialog, cancel)
        self.wait(f"the {dialog.title} dialog to close", [expect], self.only_main)

    def placed(
        self,
        what: str,
        label: str,
        entry: dict[str, Any],
        baseline: dict[str, Any],
        instruction: Instruction,
    ) -> None:
        """Check that the closed dialog left its instruction in rung 1, then remove it.

        With ``wire``, a contact instruction gets its coil first (``WIRE_COIL``, by the Out
        dialog). If the Syntax Check does not name rung 2 for the missing END, CLICK closed
        the dialog but placed nothing. The case is then ``other`` and the run stops. With
        ``wire``, the same happens if the check reports a code that the empty program's
        check did not. The wired rung is complete, so it must check clean except for the
        missing END. Once the case is accepted, the runner saves the project with ``keep``
        (``keep_case``). ``clear_rung`` then removes the rung's instructions.
        """
        if self.s.wire and instruction.kind == CONTACT:
            self.place_wired(what, label, WIRE_COIL_DIALOG, WIRE_COIL)
        check = self.check_syntax()
        known = {m.group(1) for m in _SYNTAX_CODE.finditer(baseline["text"])}
        lines = [
            line.strip()
            for line in check["text"].splitlines()
            if (m := _SYNTAX_CODE.search(line)) and m.group(1) not in known
        ]
        entry["syntax_check"] = {**check, "lines": lines}
        rung = _end_rung(check["text"])
        if rung != 2:
            entry["outcome"] = "other"
            raise Aborted(
                f"{what}: CLICK closed the dialog, but its Syntax Check names rung {rung} for "
                "the missing END, not rung 2. No instruction was placed in rung 1."
            )
        if self.s.wire and lines:
            entry["outcome"] = "other"
            raise Aborted(
                f"{what}: CLICK closed the dialog, but the wired rung's Syntax Check names "
                f"more than the empty program's does: {lines!r}"
            )
        entry["outcome"] = "accepted"
        self.log(f"{what}: accepted")
        if self.s.keep:
            self.keep_case(label, entry)
        self.clear_rung(what, baseline)

    def keep_case(self, label: str, entry: dict[str, Any]) -> None:
        """Save the project with the case's instruction in it as ``DIR/saves/<label>.ckp``.

        The runner copies CLICK's Scr*.tmp files and Project.ini into
        ``DIR/saves/<label>/click/``, as ``paste`` copies them. With ``wire``, CLICK's
        Edit > Copy then copies rung 1 to the clipboard, and the runner writes the
        clipboard's CLICK data to ``DIR/saves/<label>.clip.bin`` (``copy_rung``). The runner
        decodes both copies once CLICK has ended (``decode_kept``).

        The case's ``kept`` has these keys. ``ckp`` is the saved project and ``click`` lists
        the files copied. ``clip`` is the clipboard's file, or None. The decoding then sets
        these keys:

        - ``csv``, the files written into ``DIR/saves/<label>/csv/``;
        - ``main``, main.csv's lines after its header;
        - ``legacy``, the rungs that laddercodec lists as held in a legacy encoding or as
          unreadable;
        - ``stored``, each Scr*.tmp's instructions with their tags as stored
          (``_read_stored``);
        - ``error``, why the copy could not be read, or None.

        ``clip_csv`` is the clipboard decoded into ``DIR/saves/<label>.clip.csv``, written as
        main.csv is, or None. ``clip_error`` is what in the clipboard laddercodec cannot read
        or write, or why it could not be decoded, or None. A clipboard that cannot be read
        does not stop the run.
        """
        assert self.main is not None
        saves = self.s.out / "saves"
        saves.mkdir(exist_ok=True)
        temp = self.desktop.temp_dir(self.main)
        ckp = (saves / f"{label}.ckp").resolve()
        self.save_as(ckp, temp, prefix=f"{label}_")
        entry["kept"] = {
            "ckp": ckp,
            "click": self.copy_temp(temp, saves / label / "click"),
            "clip": None,
            "csv": None,
            "main": None,
            "legacy": None,
            "stored": None,
            "error": None,
            "clip_csv": None,
            "clip_error": None,
        }
        if self.s.wire:
            entry["kept"]["clip"] = self.copy_rung(label, saves / f"{label}.clip.bin")

    def copy_rung(self, label: str, path: Path) -> Path:
        """Copy rung 1 by CLICK's Edit > Copy and write the clipboard's CLICK data to *path*.

        The runner selects rung 1 first (``select_rung``) and empties the clipboard, so the
        data it then reads comes from that Copy. The run stops if no CLICK data is on the
        clipboard within ``Settings.timeout``.
        """
        self.select_rung(f"{label}'s Edit > Copy")
        self.on_clipboard(label, "emptied", self.desktop.empty_clipboard)
        self.command(EDIT_COPY)
        failures: set[str] = set()

        def copied(found: dict[str, Window]) -> bytes | None:
            if not self.only_main(found):
                return None
            try:
                return self.desktop.read_clipboard() or None
            except OSError as exc:  # Another program (CLICK, copying) holds the clipboard
                if str(exc) not in failures:
                    failures.add(str(exc))
                    self.log(f"cannot read the clipboard yet: {exc}")
                return None

        data = self.wait(
            "CLICK's data on the clipboard after Edit > Copy",
            [],
            copied,
            on_timeout=lambda: f"{label}: Edit > Copy left no CLICK data on the clipboard",
        )
        path.write_bytes(data)
        self.log(
            f"{label}: Edit > Copy put {len(data)} bytes on the clipboard. "
            f"The runner wrote them to {path}."
        )
        return path

    def on_clipboard(self, label: str, done: str, act: Callable[[], None]) -> None:
        """Call *act*, which sets or empties the clipboard, until it no longer fails.

        Another program may hold the clipboard open, and ClickNick's clipboard code gives up
        after about 1 s. The runner calls *act* again at each poll, for up to
        ``CLIPBOARD_WAIT`` seconds. It logs each new failure. If *act* still fails then, the
        run stops with the last failure, which says that the clipboard could not be *done*.
        """
        failures: list[str] = []

        def acted(found: dict[str, Window]) -> bool:
            try:
                act()
            except (OSError, RuntimeError) as exc:  # Another program holds the clipboard
                if str(exc) not in failures:
                    self.log(f"{label}: the clipboard could not be {done}: {exc}. Trying again.")
                failures.append(str(exc))
                return False
            if failures:
                self.log(f"{label}: the clipboard was {done} after {len(failures)} failure(s)")
            return True

        self.wait(
            f"the clipboard to be {done}",
            [],
            acted,
            timeout=CLIPBOARD_WAIT,
            on_timeout=lambda: f"{label}: the clipboard could not be {done}: {failures[-1]}",
        )

    def answer_box(
        self,
        what: str,
        entry: dict[str, Any],
        dialog: Window,
        box: Window,
        expected: list[Expect],
    ) -> bool:
        """Take CLICK's error boxes after OK as the case's answer and close them.

        Return whether CLICK closed the dialog along with the last box. If it did not, the
        runner closes the dialog by its Cancel. The runner presses each box's OK. If CLICK
        then shows another box over the dialog, the runner takes that box too, up to
        ``MAX_BOXES`` boxes. The first box's code and message are the case's ``code`` and
        ``message``. When there is more than one box, ``boxes`` lists each box's code and
        message, in order. If a box is still open ``REPRESS_AFTER`` seconds after its OK,
        the runner presses OK once more. ``ok_presses`` then counts every press. If the box
        closes just before that second press, the case's answer stands. Any other
        box, one that is not a CLICK error box with a single OK button, is a question that
        the runner does not answer. The case is then ``other`` and the run stops.
        """
        boxes: list[list[str]] = []
        presses = 0
        while True:
            controls = self.controls(box)
            error = click_error(box, controls)
            buttons = [c for c in controls if c.cls == "Button"]
            if error is None or [b.text for b in buttons] != ["OK"]:
                texts = [c.text for c in controls if c.cls == "Static" and c.text]
                entry.update(outcome="other", message=" | ".join(texts))
                raise Aborted(
                    f"{what}: CLICK asked something the runner does not answer: {texts!r}, "
                    f"buttons {[b.text for b in buttons]!r}"
                )
            if not boxes:
                entry.update(code=error[0], message=error[1])
            boxes.append([error[0], error[1]])
            number = f" (box {len(boxes)})" if len(boxes) > 1 else ""
            self.log(f"{what}: {error[0]} {error[1]}{number}")
            after = None
            for again in (False, True):
                try:
                    self.press(box, buttons[0])
                    presses += 1
                except (Aborted, OSError):
                    # The box may close between the last poll and the second press. CLICK
                    # has then taken the first press, and the case's answer stands
                    if not again or self.desktop.exists(buttons[0].hwnd):
                        raise
                    self.log(f"{what}: the box closed before the runner pressed OK again")

                def closed(
                    found: dict[str, Window],
                    current: int = box.hwnd,
                    deadline: float | None = None if again else time.monotonic() + REPRESS_AFTER,
                ) -> dict[str, Window] | str | None:
                    # Done when this box has gone and another box shows, the dialog is
                    # enabled again, or the dialog has gone. A second box may follow a moment
                    # after the first closes, so a disabled dialog alone means wait
                    if ANSWER_BOX in found and found[ANSWER_BOX].hwnd == current:
                        late = deadline is not None and time.monotonic() > deadline
                        return "late" if late else None
                    if ANSWER_BOX in found or DIALOG not in found or found[DIALOG].enabled:
                        return found
                    return None

                got = self.wait("the error box to close", expected, closed, answering=dialog.hwnd)
                if got != "late":
                    after = got
                    break
                self.log(
                    f"{what}: the box is still open {REPRESS_AFTER:g} s after its OK. "
                    "Pressing OK again."
                )
            assert isinstance(after, dict)
            if ANSWER_BOX not in after:
                break
            if len(boxes) == MAX_BOXES:
                raise Aborted(f"{what}: CLICK showed more than {MAX_BOXES} error boxes for one OK")
            box = after[ANSWER_BOX]
        if len(boxes) > 1:
            entry["boxes"] = boxes
        if presses > len(boxes):
            entry["ok_presses"] = presses
        if DIALOG not in after:
            return True
        cancel = _require(
            _child(self.controls(after[DIALOG]), cls="Button", id=2, text="Cancel"),
            f"{dialog.title}'s Cancel (2)",
        )
        self.press(after[DIALOG], cancel)
        self.wait(f"the {dialog.title} dialog to close", expected[:1], self.only_main)
        return False

    # -- import: a nickname CSV through CLICK's own import ---------------------

    def import_csvs(self) -> None:
        """Import the CSV, then with ``each_row`` each of its rows in a file of its own.

        A row's file is the CSV's header and that row, byte for byte, in ``DIR/rows/``.
        """
        assert self.s.csv is not None
        plan: list[tuple[str, Path, int | None, bytes | None]] = [("whole", self.s.csv, None, None)]
        if self.s.each_row:
            folder = self.s.out / "rows"
            folder.mkdir()
            written: list[Path] = self.result["files"].setdefault("rows", [])
            for line, row in self.rows:
                path = folder / f"line{line:03d}.csv"
                path.write_bytes(self.header + row)
                written.append(path)
                plan.append((f"line{line:03d}", path, line, row))
        (self.s.out / "mdb").mkdir()
        with self.step("import"):
            for number, (name, csv, line, row) in enumerate(plan, 1):
                self.import_one(number, name, csv, line, row)

    def import_one(
        self, number: int, name: str, csv: Path, line: int | None, row: bytes | None
    ) -> dict[str, Any]:
        """Import *csv* by File > Import > Nickname, record CLICK's answer and copy SC_.mdb.

        Return the import's entry. The method also appends the entry to ``imports`` in the
        result, and adds that list if the result has none. ``on_new_project`` can then import
        in ``new`` mode. The entry has these keys. ``name`` is ``whole``, or
        ``line014`` for the row starting on line 14. ``csv`` is the file imported. ``line``
        and ``row`` are the row's line and text (its bytes as Latin-1). ``answer`` is
        ``completed`` for the box reading "Completed!", ``message`` for that box with any
        other text, or ``errors`` for the Import Error List. ``message`` is the box's or
        list's text. ``errors`` holds the list's entries (see ``parse_import_errors``).
        ``mdb`` is the copy of SC_.mdb. ``mdb_changed_at_answer`` says whether CLICK's
        SC_.mdb had changed when the answer showed, ``mdb_changed`` whether it had changed
        once it settled, and ``mdb_changed_after_answer`` whether it changed between the two.
        ``stored`` holds the rows read from the copy once CLICK has ended. ``seconds`` is how
        long the import took. The copy goes into ``DIR/mdb/``, and the method makes that
        folder if it is missing.

        The mode is ``IMPORT_MODE`` (Delete Existing). CLICK empties the address table and
        stores what it accepts from the file. In a live run, an import in which every row
        failed, or whose header was wrong, left no rows. So ``stored`` is what CLICK made of
        this file alone.
        """
        assert self.main is not None
        label = f"import{number:02d}"
        entry: dict[str, Any] = {
            "name": name,
            "csv": csv,
            "line": line,
            "row": None if row is None else row.decode("latin-1"),
            "answer": None,
            "message": None,
            "errors": None,
            "mdb": None,
            "mdb_changed_at_answer": None,
            "mdb_changed": None,
            "mdb_changed_after_answer": None,
            "stored": None,
            "seconds": None,
        }
        self.result.setdefault("imports", []).append(entry)
        began = time.monotonic()
        self.log(f"{label}: {name}, {csv}")
        mdb = self.desktop.temp_dir(self.main) / "SC_.mdb"
        self.wait("the main window alone", [], self.only_main)
        before = _file_state(mdb)
        if before is None:
            raise Aborted(f"CLICK's SC_.mdb is not at {mdb}")
        self.command(IMPORT_NICKNAME)
        dialog = self.wait(
            "the Open dialog",
            [OPEN],
            lambda f: f[OPEN.name] if OPEN.name in f and f[OPEN.name].enabled else None,
        )
        self.record(f"{label}_open")
        controls = self.controls(dialog)
        mode = _require(
            next((c for c in controls if c.cls == "TRadioButton" and c.text == IMPORT_MODE), None),
            f"the Open dialog's {IMPORT_MODE!r} option",
        )
        if self.desktop.button_checked(mode.hwnd) != 1:
            self.press(dialog, mode)
            self.wait(
                f"{IMPORT_MODE!r} to be checked",
                [OPEN],
                lambda f: self.desktop.button_checked(mode.hwnd) == 1,
            )
        file_name = self._file_name_edit(controls)
        button = _require(
            _child(controls, cls="Button", id=1, text="&Open"), "the import Open dialog's Open (1)"
        )
        self.fill_path(file_name, csv, [OPEN])
        self.wait(
            f"the Open dialog alone, {IMPORT_MODE!r} checked",
            [OPEN],
            lambda f: len(f) == 2 and self.desktop.button_checked(mode.hwnd) == 1,
        )
        self.press(dialog, button)

        expected = [OPEN, IMPORT_STARTING, IMPORT_PROGRESS, IMPORT_DONE, IMPORT_ERRORS]

        def answered(found: dict[str, Window]) -> tuple[Expect, Window] | None:
            shown = [e for e in (IMPORT_DONE, IMPORT_ERRORS) if e.name in found]
            if len(shown) > 1:
                raise Aborted(f"{label}: CLICK shows both 'Completed!' and the error list")
            if shown and found[shown[0].name].enabled:
                return shown[0], found[shown[0].name]
            return None

        kind, box = self.wait(
            f"CLICK's answer to {label}", expected, answered, timeout=self.s.paste_timeout
        )
        at_answer = _file_state(mdb)
        entry["mdb_changed_at_answer"] = at_answer != before
        self.record(f"{label}_answer")
        controls = self.controls(box)
        if kind is IMPORT_DONE:
            texts = [c.text for c in controls if c.cls == "Static" and c.text]
            buttons = [c for c in controls if c.cls == "Button"]
            if len(texts) != 1 or [b.text for b in buttons] != ["OK"]:
                raise Aborted(
                    f"{label}: CLICK asked something the runner does not answer: {texts!r}, "
                    f"buttons {[b.text for b in buttons]!r}"
                )
            message = texts[0]
            entry.update(answer="completed" if message == "Completed!" else "message")
        else:
            memos = [c for c in controls if c.cls == "TMemo"]
            buttons = [c for c in controls if c.cls == "TButton"]
            if len(memos) != 1 or [b.text for b in buttons] != ["Ok"]:
                raise Aborted(
                    f"{label}: the runner expects the error list to have one text and one Ok "
                    f"button. It has {len(memos)} text(s) and the buttons "
                    f"{[b.text for b in buttons]!r}."
                )
            text = self.desktop.read_text(memos[0].hwnd)
            if text is None:
                raise Aborted(f"{label}: the error list's text did not answer WM_GETTEXT")
            message = text
            entry.update(answer="errors", errors=parse_import_errors(text))
        entry["message"] = message
        self.log(f"{label}: {entry['answer']}: {message!r}")
        self.press(box, buttons[0])
        # SC_.mdb's last state, and the time from which it has read that state with the main
        # window alone
        held: list[Any] = [None, 0.0]

        def settled(found: dict[str, Window]) -> bool:
            # The answer closes together with the progress window. The import is done once
            # the main window is alone and CLICK's SC_.mdb has read the same for IMPORT_SETTLE
            again = found.get(kind.name)
            if again is not None and again.hwnd != box.hwnd:
                raise Aborted(f"{label}: CLICK answered again: {_describe(again)}")
            if not self.only_main(found):
                held[0] = None
                return False
            state, now = _file_state(mdb), time.monotonic()
            if state is None or state != held[0]:
                held[:] = [state, now]
                return False
            return now - held[1] >= IMPORT_SETTLE

        self.wait(
            f"the import of {csv.name} to finish",
            [IMPORT_STARTING, IMPORT_PROGRESS, kind],
            settled,
            timeout=self.s.paste_timeout,
        )
        entry["mdb_changed"] = held[0] != before
        entry["mdb_changed_after_answer"] = held[0] != at_answer
        (self.s.out / "mdb").mkdir(exist_ok=True)
        copy = Path(shutil.copy2(mdb, self.s.out / "mdb" / f"{number:02d}-{name}.mdb"))
        entry["mdb"] = copy
        self.result["files"].setdefault("mdb", []).append(copy)
        changed = "changed" if entry["mdb_changed"] else "unchanged"
        shown = "already" if entry["mdb_changed_at_answer"] else "not yet"
        after = ", and it changed after the answer" if entry["mdb_changed_after_answer"] else ""
        self.log(
            f"{label}: SC_.mdb {changed}. It had {shown} changed when the answer showed{after}. "
            "The runner copied it."
        )
        self.record(f"{label}_done")
        entry["seconds"] = round(time.monotonic() - began, 3)
        return entry

    def read_imports(self) -> None:
        """Read the rows each import left from its copy of SC_.mdb (CLICK's file is not opened)."""
        with self.step("read"):
            for entry in self.result["imports"]:
                if entry["mdb"] is None:
                    continue
                stored = self.read_rows(Path(entry["mdb"]))
                entry["stored"] = stored
                self.log(f"{entry['name']}: {len(stored)} row(s) stored")
                for address, row in stored.items():
                    values = ", ".join(f"{column}={value!r}" for column, value in row.items())
                    self.log(f"  {address}: {values}")

    # -- export-nicknames: CLICK's nickname export, byte for byte ----------------

    def export_nicknames(self) -> None:
        """Import ``--import`` if given, then export the nicknames and describe the file's bytes.

        ``import_one`` runs the import. The export runs File > Export > Nickname and saves to
        ``DIR/click/nicknames.csv`` (``EXPORT_WRITTEN``). Once CLICK's main window is alone
        and that file has been unchanged for ``IMPORT_SETTLE``, the runner copies the file's
        bytes to ``DIR/export.csv`` and keeps ``export_facts`` of them under ``export``.
        """
        if self.s.csv is not None:
            (self.s.out / "mdb").mkdir()
            with self.step("import"):
                self.import_one(1, "whole", self.s.csv, None, None)
        if "mdb_copies" not in self.result:
            # Without --write, --open-first or --reopen, the run needs no SC_.mdb
            with self.step("export"):
                self.export()
            return
        assert self.main is not None
        mdb = self.desktop.temp_dir(self.main) / "SC_.mdb"
        if self.s.open_first:
            self.save_and_open(EXPORT_FIRST, mdb, "first_")
        if self.s.write is not None:
            with self.step("write"):
                self.write_into(mdb)
        with self.step("export"):
            self.export()
        self.copy_mdb(mdb, "exported")
        if self.s.reopen_export:
            self.save_and_open(EXPORT_SAVED, mdb, "")
            with self.step("export_reopened"):
                self.export(self.s.out / EXPORT_REOPENED, key="export_reopened")

    def save_and_open(self, name: str, mdb: Path, prefix: str) -> None:
        """Disconnect if connected, save the project as ``DIR/<name>`` and open that file.

        The steps, the copies of *mdb* (``<prefix>saved``, ``<prefix>opened``) and the
        save's entry under ``files`` (``<prefix>ckp``) are named with *prefix*.
        """
        if self.connected:
            with self.step("disconnect"):
                self.disconnect()
        temp = mdb.parent
        saved = (self.s.out / name).resolve()
        with self.step(f"{prefix}save"):
            self.save_as(saved, temp, prefix=prefix)
            self.result["files"][f"{prefix}ckp"] = saved
            self.copy_mdb(mdb, f"{prefix}saved")
        with self.step(f"{prefix}open"):
            self.open_project(saved, temp)
            self.copy_mdb(mdb, f"{prefix}opened")

    def write_into(self, mdb: Path) -> None:
        """Run ``--write`` on *mdb*, CLICK's SC_.mdb, while CLICK has the project open.

        The runner copies *mdb* as ``before_write`` first and as ``written`` after
        (``copy_mdb``). It runs the script as ``python SCRIPT MDB`` with this Python and keeps
        the script's exit code, stdout and stderr under ``write``. The run stops if the
        script exits with a code other than 0.
        """
        self.copy_mdb(mdb, "before_write")
        assert self.s.write is not None
        self.log(f"run {self.s.write} on {mdb}")
        answer = self.write_mdb(self.s.write, mdb)
        self.result["write"] = {"script": self.s.write, **answer}
        for name in ("stdout", "stderr"):
            for line in answer[name].splitlines():
                self.log(f"  {name}: {line}")
        if answer["returncode"] != 0:
            raise Aborted(f"{self.s.write.name} exited with {answer['returncode']}")
        self.copy_mdb(mdb, "written")

    def export(self, folder: Path | None = None, key: str = "export") -> dict[str, Any]:
        """Export the nicknames into *folder*, or into ``DIR`` if *folder* is None.

        CLICK writes ``click/nicknames.csv`` in that folder (``EXPORT_WRITTEN``), and the
        runner copies its bytes to ``export.csv`` there (``EXPORT_COPY``). The ``click``
        folder must not exist yet. Return the export's entry, which the method also stores
        under *key* in the result. The copy is stored under *key* in ``files``.
        ``on_new_project`` can pass a folder of its own for each export, because ``new`` has
        already copied CLICK's files into ``DIR/click/``. ``--reopen`` passes
        ``DIR/reopened`` (``EXPORT_REOPENED``) for its second export.
        """
        assert self.main is not None
        folder = self.s.out if folder is None else folder
        written = (folder / EXPORT_WRITTEN).resolve()
        written.parent.mkdir(parents=True)
        self.wait("the main window alone", [], self.only_main)
        self.command(EXPORT_NICKNAME)
        dialog = self.wait(
            "the export's Save As",
            [EXPORT_SAVE],
            lambda f: (
                f[EXPORT_SAVE.name]
                if EXPORT_SAVE.name in f and f[EXPORT_SAVE.name].enabled
                else None
            ),
        )
        self.record("export_save")
        controls = self.controls(dialog)
        name = self._file_name_edit(controls)
        button = _require(
            _child(controls, cls="Button", id=1, text="&Save"),
            "the export Save As dialog's Save (1)",
        )
        self.fill_path(name, written, [EXPORT_SAVE])
        self.press(dialog, button)
        # The result holds what the export has answered so far, after an abort too
        entry: dict[str, Any] = {"written": written, "create_prompt": None, "answer": None}
        self.result[key] = entry
        prompted: list[int | None] = [None]  # The hwnd of the prompt whose Yes was pressed
        answered: list[int | None] = [None]  # The hwnd of the box whose OK was pressed
        # The file's last state, and the time from which it has read that state with the
        # main window alone
        held: list[Any] = [None, 0.0]
        alone = [False]  # Whether the main window was alone at the last poll

        def done(found: dict[str, Window]) -> bool:
            prompt = found.get(EXPORT_CREATE.name)
            if prompt is not None and prompt.hwnd != prompted[0]:
                if prompted[0] is not None:
                    raise Aborted(f"Windows asked again to create {written}: {_describe(prompt)}")
                if not prompt.enabled:
                    return False
                self.answer_create(prompt, written, entry)
                prompted[0] = prompt.hwnd
            box = found.get(EXPORT_DONE.name)
            if box is not None and box.hwnd != answered[0]:
                if answered[0] is not None:
                    raise Aborted(f"CLICK answered the export again: {_describe(box)}")
                if not box.enabled:
                    return False
                self.answer_export(box, entry)
                answered[0] = box.hwnd
            alone[0] = self.only_main(found)
            if not alone[0]:
                held[0] = None
                return False
            state, now = _file_state(written), time.monotonic()
            if state is None or state != held[0]:
                held[:] = [state, now]
                return False
            return now - held[1] >= IMPORT_SETTLE

        def timed_out() -> str:
            if not written.is_file():
                return f"CLICK wrote no {written}"
            if not alone[0]:
                return (
                    f"CLICK wrote {written}, but its main window was not alone, enabled and "
                    "answering"
                )
            return (
                f"CLICK wrote {written}, but the file did not stay unchanged for "
                f"{IMPORT_SETTLE:g} s"
            )

        self.wait(
            f"CLICK to write {written.name}",
            [EXPORT_SAVE, EXPORT_CREATE, EXPORT_STARTING, EXPORT_DONE],
            done,
            timeout=self.s.paste_timeout,
            on_timeout=timed_out,
        )
        copy = folder / EXPORT_COPY
        copy.write_bytes(written.read_bytes())
        self.result["files"][key] = copy
        facts = export_facts(copy.read_bytes())
        entry.update(copy=copy, **facts)
        self.log(
            f"exported {facts['size']} bytes into {written} and copied them to {copy}. "
            f"BOM {facts['bom']}, UTF-8 {facts['utf8']}, CP1252 {facts['cp1252']}, "
            f"line ends {facts['line_ending']}, {len(facts['non_ascii'])} character(s) "
            "that are not ASCII"
        )
        for character in facts["non_ascii"]:
            self.log(
                f"  line {character['line']}, column {character['column']}: "
                f"{character['bytes']} (UTF-8 {character['utf8']!r}, "
                f"CP1252 {character['cp1252']!r})"
            )
        self.record("exported")
        return entry

    def answer_create(self, prompt: Window, written: Path, entry: dict[str, Any]) -> None:
        """Press Yes in the box in which Windows asks whether to create *written*.

        *written* must not exist, so that the box cannot be Windows' question whether to
        replace it. The box must have a text that holds *written*'s name, and the buttons Yes
        and No and no other. Windows words the question in its own language, so the runner
        checks only the name. The runner keeps the box's title and texts under
        ``create_prompt``. Any other box stops the run, and the runner presses nothing in it.
        """
        self.record("export_create_prompt")
        controls = self.controls(prompt)
        texts = [c.text for c in controls if c.cls == "Static" and c.text]
        buttons = [c for c in controls if c.cls == "Button"]
        labels = [b.text for b in buttons]
        if written.exists():
            raise Aborted(
                f"the export's Save As asks about {written}, which exists already: {texts!r}, "
                f"buttons {labels!r}"
            )
        if not any(written.name in text for text in texts) or sorted(labels) != ["&No", "&Yes"]:
            raise Aborted(
                "the export's Save As: Windows asked something the runner does not answer: "
                f"{texts!r}, buttons {labels!r}"
            )
        entry["create_prompt"] = {"title": prompt.title, "texts": texts}
        self.log(f"the export's Save As asks {texts!r}. The runner presses Yes.")
        self.press(prompt, buttons[labels.index("&Yes")])

    def answer_export(self, box: Window, entry: dict[str, Any]) -> None:
        """Press OK in the export's "Export Database" box if it reads ``EXPORT_COMPLETED``.

        The box must have that one text and one button, OK. The runner keeps the text under
        ``answer``. Any other box stops the run, and the runner presses nothing in it.
        """
        self.record("export_answer")
        controls = self.controls(box)
        texts = [c.text for c in controls if c.cls == "Static" and c.text]
        buttons = [c for c in controls if c.cls == "Button"]
        if texts != [EXPORT_COMPLETED] or [b.text for b in buttons] != ["OK"]:
            raise Aborted(
                f"the export: CLICK asked something the runner does not answer: {texts!r}, "
                f"buttons {[b.text for b in buttons]!r}"
            )
        entry["answer"] = texts[0]
        self.log(f"the export: {texts[0]!r}")
        self.press(box, buttons[0])

    # -- read-data: the PLC's data values into a file -------------------------

    def read_data(self) -> None:
        """Read every memory type through PLC > Read Data from PLC into ``DIR/plcdata.csv``."""
        with self.step("read_data"):
            self.wait("the main window alone", [], self.only_main)
            self.command(READ_DATA_FROM_PLC)
            dialog = self.wait("Read Data from PLC", [READ_DATA], lambda f: f.get(READ_DATA.name))
            controls = self.controls(dialog)
            every = _require(
                _labelled(controls, "TButton", "All"),
                "Read Data from PLC's All",
            )
            read = _require(
                _labelled(controls, "TButton", "Read"),
                "Read Data from PLC's Read",
            )
            self.press(dialog, every)
            boxes = [c for c in controls if c.cls == "TCheckBox"]

            def all_checked(found: dict[str, Window]) -> bool:
                return bool(boxes) and all(self.desktop.button_checked(c.hwnd) == 1 for c in boxes)

            self.wait("every memory type checked", [READ_DATA], all_checked)
            self.record("read_data")
            self.press(dialog, read)
            save = self.wait("Save", [READ_DATA, SAVE_DATA], lambda f: f.get(SAVE_DATA.name))
            self.record("save_data")
            dump = (self.s.out / "plcdata.csv").resolve()
            controls = self.controls(save)
            name = self._file_name_edit(controls)
            button = _require(
                _child(controls, cls="Button", id=1, text="&Save"),
                "the Read Data Save dialog's Save (1)",
            )
            self.fill_path(name, dump, [READ_DATA, SAVE_DATA])
            self.press(save, button)
            last: list[int | None] = [None]
            # The time at which the reading window had gone, the form was back and there was
            # still no file. That happens when CLICK writes the file elsewhere, as it did in a
            # live run before the runner set the path through ``fill_path``
            idle: list[float | None] = [None]

            def written(found: dict[str, Window]) -> bool:
                form = found.get(READ_DATA.name)
                if READING_DATA.name in found and not self.result["reading_seen"]:
                    self.result["reading_seen"] = True
                    self.log("CLICK is reading the PLC's data")
                busy = SAVE_DATA.name in found or READING_DATA.name in found
                if busy or form is None or not form.enabled:
                    idle[0] = None
                    return False
                size = dump.stat().st_size if dump.is_file() else None
                if size is None and self.result["reading_seen"]:
                    now = time.monotonic()
                    if idle[0] is None:
                        idle[0] = now
                    elif now - idle[0] >= IMPORT_SETTLE:
                        self.record("no_file")
                        raise Aborted(f"CLICK read the PLC's data but wrote no {dump.name}")
                done = size is not None and size == last[0]
                last[0] = size
                return done

            self.wait(
                f"{dump.name} to be written",
                [READ_DATA, SAVE_DATA, READING_DATA],
                written,
                timeout=self.s.paste_timeout,
            )
            self.result["files"]["plc_data"] = dump
            self.log(f"read the PLC's data into {dump} ({dump.stat().st_size} bytes)")
            self.record("read")
            close = _require(
                _labelled(self.controls(dialog), "TButton", "Close"),
                "Read Data from PLC's Close",
            )
            self.press(dialog, close)
            self.wait("Read Data from PLC to close", [READ_DATA], self.only_main)

    # -- picker: CLICK's Address Picker and what it writes into SC_.mdb ----------

    def picker(self) -> None:
        """Copy SC_.mdb, open Program > Address Picker, dump it, close it, copy SC_.mdb again."""
        assert self.main is not None
        mdb = self.desktop.temp_dir(self.main) / "SC_.mdb"
        with self.step("before"):
            self.copy_mdb(mdb, "before")
        with self.step("picker"):
            self.command(ADDRESS_PICKER)
            window = self.wait("the Address Picker", [PICKER], lambda f: f.get(PICKER.name))
            self.record("picker")
            controls = self.controls(window)
            grids = [c for c in controls if c.cls == "TStringGrid"]
            if len(grids) != 1:
                raise Aborted(f"the Address Picker has {len(grids)} grid(s), not one")
            grid, at_open = grids[0], {c.hwnd for c in controls}
            for number, token in enumerate(self.s.keys, 1):
                # The grid's in-place editor, once it shows, is a control the picker did not
                # have when it opened
                now = self.controls(window)
                new = [c for c in now if c.hwnd not in at_open and c.visible and c.cls == "TEdit"]
                target = new[-1] if new else grid
                self.log(f"key {token!r} to {target.cls} {target.hwnd}")
                if token.startswith("find:"):
                    if new:
                        raise Aborted(
                            f"the key {token!r} came while CLICK's editor showed. Find does "
                            "not move the cursor while the editor shows, so the keys after it "
                            "would edit the editor's row. Send RETURN before the find: key to "
                            "close the editor."
                        )
                    # The Find box (an Edit in a TComboBox) and its Find button
                    boxes = {c.hwnd for c in now if c.cls == "TComboBox"}
                    edit = _require(
                        next((c for c in now if c.cls == "Edit" and c.parent in boxes), None),
                        "the Find box",
                    )
                    button = _require(
                        _labelled(now, "TButton", "Find"),
                        "the Address Picker's Find",
                    )
                    answered = self.desktop.set_text(edit.hwnd, token[len("find:") :])
                    answered = answered and self.send_press(window, button)
                elif token.startswith("chars:"):
                    answered = self.desktop.send_chars(target.hwnd, token[len("chars:") :])
                elif token.startswith("text:"):
                    answered = self.desktop.set_text(target.hwnd, token[len("text:") :])
                else:
                    answered = self.desktop.send_key(target.hwnd, _VIRTUAL_KEYS[token])
                if not answered:
                    raise Aborted(
                        f"CLICK did not answer the key {token!r} within 5 s. "
                        "A box may have opened over the Address Picker."
                    )
                # The key was sent, not posted, so CLICK has handled it already. The run
                # stops if a window has come over the picker
                self.wait(
                    f"the Address Picker after the key {token!r}",
                    [PICKER],
                    lambda f: (shown := f.get(PICKER.name)) is not None and shown.enabled,
                )
                self.after_key(window, token, at_open)
                self.record(f"key{number:02d}")
            self.result["close"] = "ok" if self.s.ok else "cancel" if self.s.cancel else "wm_close"
            if self.s.ok or self.s.cancel:
                label = "OK" if self.s.ok else "Cancel"
                button = _require(
                    _labelled(self.controls(window), "TButton", label),
                    f"the Address Picker's {label}",
                )
                self.press(window, button)
            else:
                self.desktop.close(window.hwnd)
            self.wait("the Address Picker to close", [PICKER], self.only_main)
        with self.step("after"):
            self.copy_mdb(mdb, "after")

    def after_key(self, window: Window, token: str, at_open: set[int]) -> None:
        """Record what the Address Picker shows after *token* under ``keys``.

        The record holds the editor's text, whether the editor shows, and the hints that
        CLICK shows under the editor.
        """
        now = self.controls(window)
        editors = [c for c in now if c.hwnd not in at_open and c.cls == "TEdit"]
        editor = editors[-1] if editors else None
        hints = [
            " ".join(c.text.split())
            for c in now
            if c.hwnd not in at_open and c.cls == "TStaticText" and c.visible and c.text
        ]
        entry = {
            "key": token,
            "editor": None if editor is None else self.desktop.read_text(editor.hwnd),
            "editor_shown": None if editor is None else editor.visible,
            "hints": hints,
        }
        self.result["keys"].append(entry)
        self.log(f"  editor {entry['editor']!r} (shown {entry['editor_shown']}), hints {hints!r}")

    def copy_mdb(self, mdb: Path, label: str) -> None:
        """Wait until the main window is alone and *mdb* is unchanged for ``IMPORT_SETTLE``.

        Then copy it to ``DIR/mdb/<label>.mdb`` (``mdb_copies``).
        """
        held: list[Any] = [None, 0.0]

        def settled(found: dict[str, Window]) -> bool:
            if not self.only_main(found):
                held[0] = None
                return False
            state, now = _file_state(mdb), time.monotonic()
            if state is None or state != held[0]:
                held[:] = [state, now]
                return False
            return now - held[1] >= IMPORT_SETTLE

        self.wait(f"SC_.mdb to settle ({label})", [], settled)
        folder = self.s.out / "mdb"
        folder.mkdir(exist_ok=True)
        copy = Path(shutil.copy2(mdb, folder / f"{label}.mdb"))
        self.result["mdb_copies"][label] = {"mdb": copy, "rows": None}
        self.log(f"copied SC_.mdb as {label}")

    def read_mdb_copies(self) -> None:
        """Read the rows of each copy of SC_.mdb (CLICK's file is not opened)."""
        with self.step("read"):
            for label, entry in self.result["mdb_copies"].items():
                entry["rows"] = self.read_rows(Path(entry["mdb"]))
                self.log(f"{label}: {len(entry['rows'])} row(s): {', '.join(entry['rows'])}")

    # -- reopen: what CLICK does with its Project.ini over save and open ---------

    def reopen(self) -> None:
        """Save, edit Project.ini, save again, open that save, and save once more.

        The runner disconnects CLICK first, so that CLICK has no PLC to compare the opened
        project with. At each point (``first``, ``second``, ``opened``, ``third``) it copies
        CLICK's files into ``DIR/<point>/click/`` (``copy_point``). Between ``first`` and
        ``second`` it adds ``ini_add`` to the end of the Project.ini in the temp folder of
        the CLICK that it started (``edit_ini``). After each copy it reads ``plc_name`` from
        what System Configuration shows (``read_plc_name``).
        """
        assert self.main is not None
        temp = self.desktop.temp_dir(self.main)
        with self.step("disconnect"):
            self.disconnect()
        for point in ("first", "second"):
            if point == "second" and self.s.ini_add is not None:
                with self.step("ini"):
                    self.edit_ini(temp / "Project.ini")
            with self.step(f"{point}_save"):
                self.save_as((self.s.out / f"{point}.ckp").resolve(), temp, prefix=f"{point}_")
                self.copy_point(point, temp)
                self.read_plc_name(point)
        with self.step("open"):
            self.open_project((self.s.out / "second.ckp").resolve(), temp)
            self.copy_point("opened", temp)
            self.read_plc_name("opened")
        with self.step("third_save"):
            self.save_as((self.s.out / "third.ckp").resolve(), temp, prefix="third_")
            self.copy_point("third", temp)
            self.read_plc_name("third")

    def read_plc_name(self, point: str) -> None:
        """Open System Configuration, keep its PLC Name as *point*'s ``plc_name``, and Cancel.

        The PLC Name is the form's only TEdit. The first time the form opens, a notice shows
        over it. The runner closes the notice by WM_CLOSE, as the close button on its title
        bar does. It presses OK on neither the notice nor the form.
        """
        self.wait("the main window alone", [], self.only_main)
        self.command(SYSTEM_CONFIGURATION)
        closed: set[int] = set()

        def shown(found: dict[str, Window]) -> Window | None:
            notice = found.get(SYSTEM_CONFIG_NOTICE.name)
            if notice is not None:
                if notice.hwnd not in closed:
                    closed.add(notice.hwnd)
                    self.log("close System Configuration's notice")
                    self.desktop.close(notice.hwnd)
                return None
            form = found.get(SYSTEM_CONFIG.name)
            return form if form is not None and form.enabled else None

        form = self.wait("System Configuration", [SYSTEM_CONFIG, SYSTEM_CONFIG_NOTICE], shown)
        self.record(f"{point}_system_config")
        controls = self.controls(form)
        edits = [c for c in controls if c.cls == "TEdit"]
        if len(edits) != 1:
            raise Aborted(f"System Configuration has {len(edits)} TEdit(s), not one")
        name = self.desktop.read_text(edits[0].hwnd)
        if name is None:
            raise Aborted("System Configuration's PLC Name did not answer")
        self.result["points"][point]["plc_name"] = name
        self.log(f"{point}: System Configuration shows the PLC Name {name!r}")
        cancel = _require(
            _labelled(controls, "TButton", "Cancel"),
            "System Configuration's Cancel",
        )
        self.press(form, cancel)
        self.wait("System Configuration to close", [SYSTEM_CONFIG], self.only_main)

    def edit_ini(self, ini: Path) -> None:
        """Add ``ini_add``'s lines (separated by ``\\n`` or line breaks) to the end of *ini*.

        Each line ends with CRLF, as CLICK ends its lines."""
        assert self.s.ini_add is not None
        before = ini.read_bytes()
        lines = self.s.ini_add.replace("\\n", "\n").replace("\r\n", "\n").split("\n")
        added = "".join(f"{line}\r\n" for line in lines if line).encode("ascii")
        joint = b"" if not before or before.endswith(b"\n") else b"\r\n"
        ini.write_bytes(before + joint + added)
        self.result["ini_added"] = (joint + added).decode("ascii")
        self.log(f"added {added!r} to {ini}")

    def copy_point(self, point: str, temp: Path) -> None:
        """Copy CLICK's files into ``DIR/<point>/click/`` and record the point under ``points``.

        The record holds the main window's title, the status bar and Project.ini's text.
        The text is decoded as Latin-1, so every byte is kept."""
        main = classify(self.desktop.windows(self.pid), [])[0].get(MAIN)
        bar = self.read_status_bar()
        copied = self.copy_temp(temp, self.s.out / point / "click")
        ini = next((p for p in copied if p.name == "Project.ini"), None)
        self.result["points"][point] = {
            "title": main.title if main is not None else None,
            "status_bar": bar.panes if bar is not None else None,
            "files": copied,
            "project_ini": ini.read_bytes().decode("latin-1") if ini is not None else None,
        }

    def open_project(self, ckp: Path, temp: Path) -> None:
        """Open *ckp* by File > Open Project, and wait until CLICK has opened it.

        The open has begun once Project Reading shows, or the main window's title names no
        project, or the Scr*.tmp files differ from those before the command. The title may
        name *ckp* already, because ``reopen`` opens the project that it saved last. So the
        title alone does not show that the open has begun.

        Once the open has begun, the wait ends when the title names *ckp*, the main window
        is alone, and CLICK's Scr*.tmp files are the same on two polls in a row.
        """
        self.wait("the main window alone", [], self.only_main)
        before = _scr_state(temp)
        self.command(OPEN_PROJECT)
        dialog = self.wait("Open", [OPEN], lambda f: f.get(OPEN.name))
        self.record("open")
        controls = self.controls(dialog)
        name = self._file_name_edit(controls)
        button = _require(
            _child(controls, cls="Button", id=1, text="&Open"), "the Open dialog's Open (1)"
        )
        self.fill_path(name, ckp, [OPEN])
        self.press(dialog, button)
        last: list[object] = [None]
        begun = [False]

        def opened(found: dict[str, Window]) -> bool:
            main = found.get(MAIN)
            state = _scr_state(temp)
            if (
                PROJECT_READING.name in found
                or (main is not None and _project_file(main.title) is None)
                or (state and state != before)
            ):
                begun[0] = True
            if not begun[0]:
                return False
            if main is None or _project_file(main.title) != ckp.name or not self.only_main(found):
                return False
            done = bool(state) and state == last[0]
            last[0] = state
            return done

        self.wait(
            f"{ckp.name} to open",
            [OPEN, PROJECT_READING],
            opened,
            unloading=True,
            timeout=self.s.paste_timeout,
        )
        self.log(f"opened {ckp}")
        self.record("opened")

    def fill_path(self, edit: Control, path: Path, expected: list[Expect]) -> None:
        """Set a file dialog's File name *edit* to *path*, and wait until it keeps *path*.

        The edit must read *path* for ``FILL_SETTLE`` seconds. Whenever it reads something
        else, the runner sets it again.

        A dialog that is still opening can empty the edit after the path is set. In live runs
        on 2026-11-16, the runner filled CLICK's Read Data Save dialog as soon as it showed.
        CLICK then saved plcdata.csv into the folder that it last saved in. Later runs met
        that file as "plcdata.csv already exists". In one run, the edit read '' after the
        path was set. When the runner filled the dialog after a ``--record`` dump, the dialog
        kept the path.
        """
        text = str(path)
        held: list[float | None] = [None]

        def holds(found: dict[str, Window]) -> bool:
            now = self.desktop.read_text(edit.hwnd)
            if now != text:
                if held[0] is not None:
                    self.log(f"the File name edit reads {now!r}; setting the path again")
                held[0] = None
                self.desktop.set_text(edit.hwnd, text)
                return False
            if held[0] is None:
                held[0] = time.monotonic()
            return time.monotonic() - held[0] >= FILL_SETTLE

        self.desktop.set_text(edit.hwnd, text)
        self.wait("the File name edit to keep the path", expected, holds)

    def _file_name_edit(self, controls: list[Control]) -> Control:
        """Return a file dialog's File name edit, the Edit 1148 inside the ComboBox 1148."""
        boxes = {c.hwnd for c in controls if c.cls == "ComboBox" and c.id == 1148}
        return _require(
            next(
                (c for c in controls if c.cls == "Edit" and c.id == 1148 and c.parent in boxes),
                None,
            ),
            "the File name edit (1148)",
        )

    def save(self) -> Path:
        """Save the project as ``DIR/<name>.ckp`` and copy CLICK's files into ``DIR/click/``.

        The name is the CSV's stem in ``paste``, and ``--cpu`` in ``new`` and ``draw``. Job
        scripts override this method to act after the save, so it takes no arguments.
        """
        if self.s.command in ("new", "draw"):
            name = self.s.cpu
        else:
            name = self.s.csv and self.s.csv.stem
        assert self.main is not None and name is not None
        ckp = (self.s.out / f"{name}.ckp").resolve()
        temp = self.desktop.temp_dir(self.main)
        with self.step("save"):
            self.save_as(ckp, temp)
            stale = sorted(set(self._scr_before) & set(_scr_state(temp)))
            if stale:
                before = "the paste" if self.s.command == "paste" else "the save"
                raise Aborted(
                    f"{', '.join(name for name, _, _ in stale)} in CLICK's temp folder "
                    f"predates {before}, and the save did not change it. It may be left over "
                    "from another run."
                )
            self.result["files"]["ckp"] = ckp
        with self.step("copy"):
            self.result["files"]["click"] = self.copy_temp(temp, self.s.out / "click")
        return ckp

    def save_as(self, ckp: Path, temp: Path, *, prefix: str = "") -> None:
        """Save the project as *ckp*, a file that does not exist, and wait until CLICK saved.

        CLICK has saved once its title names the file, the file exists, and its Scr*.tmp
        files in *temp* differ from before Save As and are the same on two polls in a row.
        The ``--record`` dumps are labelled *prefix* followed by ``save_as`` and ``saved``.
        """
        unsaved = _scr_state(temp)
        self.command(SAVE_PROJECT_AS)
        dialog = self.wait("Save As", [SAVE_AS], lambda f: f.get(SAVE_AS.name))
        self.record(f"{prefix}save_as")
        controls = self.controls(dialog)
        name = self._file_name_edit(controls)
        button = _require(
            _child(controls, cls="Button", id=1, text="&Save"), "the Save As dialog's Save (1)"
        )
        self.fill_path(name, ckp, [SAVE_AS])
        self.press(dialog, button)
        last: list[object] = [None]

        def saved(found: dict[str, Window]) -> bool:
            main = found.get(MAIN)
            if main is None or _project_file(main.title) != ckp.name or not ckp.is_file():
                return False
            if not self.only_main(found):
                return False
            state = _scr_state(temp)
            done = bool(state) and state != unsaved and state == last[0]
            last[0] = state
            return done

        self.wait(f"the save to {ckp.name}", [SAVE_AS], saved, timeout=self.s.paste_timeout)
        self.log(f"saved {ckp}")
        self.record(f"{prefix}saved")

    def copy_temp(self, temp: Path, click_dir: Path) -> list[Path]:
        """Copy CLICK's Scr*.tmp files and Project.ini from *temp* into *click_dir*.

        *click_dir* is a new folder. Return the files copied. The run stops if there is no
        Scr*.tmp.
        """
        from clicknick.utils.click_temp import scr_files

        click_dir.mkdir(parents=True)
        copied: list[Path] = []
        for path in [*scr_files(temp), temp / "Project.ini"]:
            if path.is_file():
                copied.append(Path(shutil.copy2(path, click_dir / path.name)))
            else:
                self.log(f"not found: {path}")
        if not any(p.name != "Project.ini" for p in copied):
            raise Aborted(f"no Scr*.tmp in {temp}")
        self.log(f"copied {', '.join(p.name for p in copied)} into {click_dir}")
        return copied

    def disconnect(self, *, label: str | None = "disconnected") -> None:
        self.command(DISCONNECT)
        prompt = self.wait(
            "Disconnect from PLC?",
            [DISCONNECT_PROMPT],
            lambda f: f.get(DISCONNECT_PROMPT.name),
        )
        controls = self.controls(prompt)
        _require(
            _child(controls, cls="Static", id=65535, text="Disconnect from PLC?"),
            "'Disconnect from PLC?'",
        )
        yes = _require(
            _child(controls, cls="Button", id=6, text="&Yes"), "the Disconnect question's Yes (6)"
        )
        self.press(prompt, yes)
        self.wait("the main window, disconnected", [DISCONNECT_PROMPT], self.only_main)
        self.connected = False
        self.status_bar(label)
        if label:
            self.record(label)

    def close(self) -> None:
        assert self.main is not None and self.pid is not None
        with self.step("close"):
            self.desktop.close(self.main)
            # CLICK unloads the project first. The main window's title then names no
            # project, and then the window goes
            self.wait(
                "CLICK to exit",
                [],
                lambda f: False,
                exits=True,
                unloading=True,
                timeout=self.s.paste_timeout,
            )
            self.result["click"]["closed"] = True
            self.log("CLICK exited")
            self.note_temp()

    def decode_saved(self) -> None:
        with self.step("decode"):
            saved = self.decode(self.s.out / "click", self.s.out / "csv")
            files = [saved.main_csv, *saved.subroutine_csvs]
            self.result["files"]["csv"] = files
            self.log(f"decoded {', '.join(p.name for p in files)}")
            self.check_landed(saved.main_csv)

    def decode_drawn(self) -> None:
        """Decode ``DIR/drawn/click/`` into ``DIR/drawn/csv/``, and keep each program's rows.

        ``drawn`` in result.json gets the CSV files, the main program's rows (``main``) and
        each subroutine's rows (``subroutines``, by its CSV's name). The rows leave out the
        CSV's header.
        """
        with self.step("decode"):
            drawn = self.result["drawn"]
            folder = self.s.out / "drawn"
            saved = self.decode(folder / "click", folder / "csv")
            drawn["csv"] = [saved.main_csv, *saved.subroutine_csvs]

            def rows(path: Path) -> list[str]:
                return path.read_text(encoding="utf-8").splitlines()[1:]

            drawn["main"] = rows(saved.main_csv)
            drawn["subroutines"] = {p.stem: rows(p) for p in saved.subroutine_csvs}
            self.log(f"decoded {', '.join(p.name for p in drawn['csv'])}")

    def decode_kept(self) -> None:
        """Decode each kept case's copy of CLICK's files and read the tags stored in it.

        The method reads every copy not read yet, after an abort too, and writes the case's
        line again with what was read. If a copy cannot be read, its ``error`` says why.
        Once all are read, any such copy fails the step. A kept clipboard (``clip``) is
        decoded too, into ``DIR/saves/<label>.clip.csv``. Its ``clip_error`` names what in it
        laddercodec cannot read or write (``_decode_clip``), or says why it cannot be decoded
        at all. A clipboard that cannot be read fails nothing, because it may hold what
        laddercodec cannot read yet. A carried case's copy was kept in the run that tried the
        case. It is decoded into this run's ``DIR/saves/``.
        """
        from clicknick.utils.click_temp import scr_files

        with self.step("decode"):
            failed = []
            for entry in self.result["cases"]:
                kept = entry["kept"]
                if kept is None or kept["csv"] is not None or kept["error"] is not None:
                    continue
                # The case's number in this run's cases file names its folder, so no two
                # cases share one. That holds for a carried case too, although its save was
                # named in the run that tried it
                label = f"case{entry['index']:02d}"
                click = Path(kept["ckp"]).with_suffix("") / "click"
                if kept.get("clip") is not None:
                    self.decode_kept_clip(label, kept)
                try:
                    saved = self.decode(click, self.s.out / "saves" / label / "csv")
                    kept["csv"] = [saved.main_csv, *saved.subroutine_csvs]
                    lines = saved.main_csv.read_text(encoding="utf-8").splitlines()
                    kept["main"] = lines[1:]
                    kept["legacy"] = [asdict(e) for e in saved.legacy_encodings]
                    kept["stored"] = {p.name: self.read_stored(p) for p in scr_files(click)}
                except Exception as exc:
                    kept["error"] = f"{type(exc).__name__}: {exc}"
                    failed.append(label)
                    self.log(
                        f"{label}: the saved copy of CLICK's files could not be read: {kept['error']}"
                    )
                    self.write_case(entry)
                    continue
                self.log(f"{label}: main.csv {kept['main']!r}")
                self.write_case(entry)
            if failed:
                raise RuntimeError(f"the copies of {', '.join(failed)} could not be read")

    def decode_kept_clip(self, label: str, kept: dict[str, Any]) -> None:
        """Decode the clipboard that *kept* holds into ``DIR/saves/<label>.clip.csv``.

        ``clip_csv`` is None when the file is not written. ``clip_error`` keeps what in the
        clipboard laddercodec cannot read or write (``_decode_clip``), or why it cannot be
        decoded at all.
        """
        csv = self.s.out / "saves" / f"{label}.clip.csv"
        try:
            csv.parent.mkdir(parents=True, exist_ok=True)
            decoded = self.decode_clip(Path(kept["clip"]), csv)
        except Exception as exc:
            kept["clip_error"] = f"{type(exc).__name__}: {exc}"
            self.log(f"{label}: the clipboard could not be decoded: {kept['clip_error']}")
            return
        kept["clip_error"] = decoded.unreadable
        if decoded.written:
            kept["clip_csv"] = csv
            self.log(f"{label}: the clipboard decoded into {csv}")
        if decoded.unreadable is not None:
            self.log(f"{label}: laddercodec cannot read all of the clipboard: {decoded.unreadable}")

    def check_landed(self, main_csv: Path) -> None:
        """Abort unless the saved main program holds the rungs pasted.

        Nothing in CLICK shows that a paste is done, so this is the check. A paste that did
        not land leaves the new project's empty main program. That happens when another
        program took the clipboard, or when CLICK refused the payload. The rungs pasted are
        those of ``paste_csv``, so they include the end() that ``--add-end`` added.
        """
        from laddercodec import read_csv

        from clicknick.ladder.program import is_empty_rung

        assert self.paste_csv is not None
        pasted = read_csv(self.paste_csv)
        saved = read_csv(main_csv)
        same = pasted == saved[: len(pasted)]
        self.result["rungs"] = {"pasted": len(pasted), "saved_main": len(saved), "same": same}
        self.log(
            f"the saved main program has {len(saved)} rung(s), and {len(pasted)} were pasted. "
            f"The first {len(pasted)} {'match' if same else 'differ from'} the CSV."
        )
        if len(saved) < len(pasted) or (
            not all(is_empty_rung(r) for r in pasted) and all(is_empty_rung(r) for r in saved)
        ):
            raise Aborted(
                f"the paste did not land. The saved main program has {len(saved)} rung(s), "
                f"{sum(not is_empty_rung(r) for r in saved)} of them not empty, "
                f"and {len(pasted)} were pasted."
            )

    # -- cleanup --------------------------------------------------------------

    def abort(self, reason: str) -> None:
        """Dump every window, then end CLICK without saving and check it is gone."""
        self.log(f"ABORT: {reason}")
        if self.pid is None:
            return
        try:
            if self.desktop.alive(self.pid):
                self.dump(self.s.out / "abort", "abort")
        except Exception as exc:
            self.log(f"could not dump the windows: {exc!r}")
        if self.connected and self.main is not None and self.desktop.alive(self.pid):
            try:
                found, unexpected = classify(self.desktop.windows(self.pid), [])
                unexpected = self._without_ignored(unexpected)
                if not self.desktop.idle(self.main, IDLE_TIMEOUT):
                    self.log("not disconnecting: CLICK does not answer")
                elif unexpected or not self.only_main(found):
                    self.log("not disconnecting: a dialog is open")
                else:
                    self.disconnect(label=None)
                    self.log("disconnected")
            except ClickErrorBox as exc:
                # This box did not stop the run. So it is kept apart from click_error, which
                # holds the code of the box that did
                self.result["cleanup_click_error"] = exc.code
                self.log(f"could not disconnect: {exc}")
            except Exception as exc:
                self.log(f"could not disconnect: {exc}")
        self.end_click()

    def end_click(self) -> None:
        """Terminate CLICK if it still runs and wait until it is gone.

        The runner leaves CLICK's temp folder alone, because CLICK looks after it. The log
        says whether the folder is still there.
        """
        if self.pid is None:
            return
        if self.desktop.alive(self.pid):
            self.log("terminating CLICK")
            self.desktop.terminate(self.pid)
        deadline = time.monotonic() + self.s.timeout
        while self.desktop.alive(self.pid) and time.monotonic() < deadline:
            time.sleep(self.s.poll)
        gone = not self.desktop.alive(self.pid)
        self.result["click"]["closed"] = gone
        self.log("CLICK is gone" if gone else "CLICK is STILL RUNNING")
        if gone:
            self.note_temp()

    def note_temp(self) -> None:
        """Log whether CLICK's temp folder is there.

        CLICK looks after it, and the runner never deletes one.
        """
        if self.main is not None:
            temp = self.desktop.temp_dir(self.main)
            self.log(f"{temp} {'is still there' if temp.exists() else 'is gone'}")

    # -- the whole run -----------------------------------------------------------

    def execute(self) -> dict[str, Any]:
        out = self.s.out
        if out.exists() and (not out.is_dir() or any(out.iterdir())):
            self.result.update(
                status="refused",
                step="refuse",
                reason=f"{out} is a file or a folder that is not empty. Give --out a new or empty folder.",
            )
            return self.finish(write=False)
        out.mkdir(parents=True, exist_ok=True)
        self.log_path = out / "run.log"
        self.result["files"]["run_log"] = self.log_path
        self.log(f"{self.s.command} into {out}")
        # Every way out below writes result.json. Nothing is started until the checks pass
        refused: str | None = None
        try:
            with self.step("refuse"):
                self.refuse_checks()
        except Refused as exc:
            refused = str(exc)
        except KeyboardInterrupt:
            refused = "interrupted (Ctrl+C) before CLICK was started"
        except Exception as exc:
            refused = f"the checks before starting CLICK failed: {type(exc).__name__}: {exc}"
        if refused is not None:
            self.log(f"REFUSED: {refused}")
            self.result.update(status="refused", reason=refused)
            return self.finish()
        if self.s.command == "try":
            self.write_carried()

        try:
            try:
                self.launch()
                if self.s.command in ("new", "draw"):
                    project = self.new_project()
                    if self.s.command == "new" and self.on_new_project is not None:
                        with self.step("on_new_project"):
                            self.on_new_project(self, project)
                elif self.s.offline:
                    self.close_startup()
                else:
                    self.connect()
                if self.s.command == "paste":
                    self.paste()
                    self.syntax_check()
                    self.save()
                elif self.s.command == "try":
                    self.try_cases()
                elif self.s.command == "import":
                    self.import_csvs()
                elif self.s.command == "export-nicknames":
                    self.export_nicknames()
                elif self.s.command == "read-data":
                    self.read_data()
                elif self.s.command == "reopen":
                    self.reopen()
                elif self.s.command == "picker":
                    self.picker()
                elif self.s.command == "draw":
                    self.draw()
                if self.connected:
                    self.disconnect_step()
                # draw saves after its last change, so CLICK closes without a save prompt
                if self.s.command in ("paste", "draw") or (
                    self.s.command == "new" and self.on_new_project is None
                ):
                    self.close()
                else:
                    # End CLICK instead of closing it, because closing may show a save prompt
                    # that nobody has recorded yet. Either the new project was never saved,
                    # or (try --keep) a Delete changed it after the last save. Every try
                    # leaves the project changed. In new, on_new_project may change it too
                    with self.step("close"):
                        self.end_click()
                    if not self.result["click"]["closed"]:
                        raise Aborted("CLICK did not end")
            except Aborted as exc:
                if isinstance(exc, ClickErrorBox):
                    self.result["click_error"] = exc.code
                self.stop(str(exc))
            except KeyboardInterrupt:
                self.stop("interrupted (Ctrl+C)")
            except Exception as exc:
                self.stop(f"{type(exc).__name__}: {exc}")
        finally:
            self.end_click_surely()  # Whatever happened, no CLICK of the runner's outlives it
        if self.result["status"] is None and self.result["click"]["closed"] is not True:
            self.result.update(status="aborted", reason="CLICK did not end")

        if self.result["status"] is None and self.s.command in ("paste", "draw"):
            try:
                if self.s.command == "paste":
                    self.decode_saved()
                else:
                    self.decode_drawn()
            except Aborted as exc:
                self.result.update(status="aborted", reason=str(exc))
                self.log(f"ABORT: {exc}")
            except KeyboardInterrupt:
                self.result.update(status="aborted", reason="interrupted (Ctrl+C) while decoding")
                self.log("ABORT: interrupted (Ctrl+C) while decoding")
            except Exception as exc:
                self.result.update(status="aborted", reason=f"decoding failed: {exc}")
                self.log(f"ABORT: decoding failed: {exc}")
        if self.result["click"]["closed"] is True:
            if self.s.command == "import" or (
                self.s.command == "export-nicknames" and self.s.csv is not None
            ):
                self.read_after_click(self.read_imports, "reading the copies of SC_.mdb")
            if "mdb_copies" in self.result and self.s.command == "export-nicknames":
                self.read_after_click(self.read_mdb_copies, "reading the copies of SC_.mdb")
            if self.s.command == "picker":
                self.read_after_click(self.read_mdb_copies, "reading the copies of SC_.mdb")
            elif self.s.command == "try" and self.s.keep:
                self.read_after_click(self.decode_kept, "decoding the kept cases")
        if self.result["status"] is None:
            self.result["status"] = "ok"
        return self.finish()

    def read_after_click(self, read: Callable[[], None], what: str) -> None:
        """Call *read* on the copies made while CLICK ran, once CLICK has ended, after an abort too.

        The imports or cases done before an abort keep what was read of them. The step that
        the abort names stays the result's step. If *read* fails and the run had not stopped,
        the run aborts, and the reason names the read by *what*.
        """
        stopped_at = self.result["step"] if self.result["status"] is not None else None
        try:
            read()
            return
        except KeyboardInterrupt:
            reason = f"interrupted (Ctrl+C) while {what}"
        except Exception as exc:
            reason = f"{what} failed: {type(exc).__name__}: {exc}"
        finally:
            if stopped_at is not None:
                self.result["step"] = stopped_at
        if self.result["status"] is None:
            self.result.update(status="aborted", reason=reason)
            self.log(f"ABORT: {reason}")
        else:
            self.log(reason)

    def stop(self, reason: str) -> None:
        """Abort the run for *reason*. Log a cleanup that is cut short (Ctrl+C again)."""
        self.result.update(status="aborted", reason=reason)
        try:
            self.abort(reason)
        except BaseException as exc:
            self.log(f"the cleanup was cut short: {exc!r}")

    def end_click_surely(self) -> None:
        """Call ``end_click`` unless CLICK is known to have ended. Call it again if it fails.

        The method logs what still fails. The job that CLICK runs in (``Desktop.launch``) ends
        it when the runner's process ends.
        """
        if self.result["click"]["closed"] is True:
            return
        for _ in range(2):
            try:
                self.end_click()
                return
            except BaseException as exc:
                self.log(f"ending CLICK failed: {exc!r}")

    def disconnect_step(self) -> None:
        with self.step("disconnect"):
            self.disconnect()

    def finish(self, *, write: bool = True) -> dict[str, Any]:
        self.result["elapsed"] = round(time.monotonic() - self.started, 3)
        if self.s.command == "try" and self.cases:
            self.result["cases"].sort(key=lambda entry: entry["index"])
            answered = sum(entry["outcome"] is not None for entry in self.result["cases"])
            self.result["left"] = len(self.cases) - answered
            self.result["crashed"] = [
                {"index": entry["index"], "id": entry["id"]}
                for entry in self.result["cases"]
                if entry["outcome"] == "crashed"
            ]
        if write:
            self.result["files"]["result"] = self.s.out / "result.json"
        text = json.dumps(self.result, indent=2, default=_json_default)
        if write:
            self.log(f"status {self.result['status']}")
            (self.s.out / "result.json").write_text(text + "\n", encoding="utf-8")
        return json.loads(text)


def _project_file(title: str) -> str | None:
    """Return the project file that a main window's title names ("NewProject4.ckp"), or None.

    In CLICK 4.00 the title starts with ``CLICK Programming Software (Version4.00) - ``.
    The comment at ``_MAIN_TITLE`` gives the start in 3.x. Then come ``<file>.ckp``,
    `` - [<program>]`` while a program is open, and `` (Not Responding)`` while CLICK does
    not answer.
    """
    title = title.removesuffix(_NOT_RESPONDING)
    prefix = _MAIN_TITLE.match(title)
    if prefix is None:
        return None
    match = re.match(r"(.+?\.ckp)(?: - .*)?$", title[prefix.end() :], re.IGNORECASE)
    return match.group(1) if match else None


def _scr_state(folder: Path) -> tuple[tuple[str, int, int], ...]:
    from clicknick.utils.click_temp import scr_files

    state = []
    for path in scr_files(folder):
        try:
            stat = path.stat()
        except OSError:
            return ()
        state.append((path.name, stat.st_size, stat.st_mtime_ns))
    return tuple(state)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"{text} is not a number of cases above 0")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="click_runner.py",
        description="Drive CLICK v4 without a person at the keyboard. See this file's docstring.",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out", type=Path, required=True, help="a folder that is new or empty")
    common.add_argument("--click-exe", type=Path, default=DEFAULT_EXE, help="CLICK.exe to start")
    common.add_argument(
        "--password",
        default=None,
        help=f"Login password (default: CLICK_RUNNER_PASSWORD, else {DEFAULT_PASSWORD!r})",
    )
    common.add_argument(
        "--user-type",
        default=None,
        help="Login User Type to enter when CLICK leaves it empty "
        f"(default: CLICK_RUNNER_USER_TYPE, else {DEFAULT_USER_TYPE!r})",
    )
    common.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"seconds each step may wait for a dialog (default {DEFAULT_TIMEOUT:g})",
    )
    common.add_argument(
        "--paste-timeout",
        type=float,
        default=DEFAULT_PASTE_TIMEOUT,
        help="the longest CLICK may stay busy pasting, checking, saving or closing, in seconds "
        f"(default {DEFAULT_PASTE_TIMEOUT:g})",
    )
    common.add_argument(
        "--plc",
        default=None,
        metavar="NAME",
        help="the PLC name that the status bar must show once connected (default: any)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    paste = commands.add_parser(
        "paste", parents=[common], help="paste one ladder CSV into the main program and save"
    )
    paste.add_argument("csv", type=Path, help="the ladder CSV")
    paste.add_argument(
        "--add-end",
        action="store_true",
        help="paste the CSV with an unconditional end() rung after its rungs, unless its last "
        "rung is one already",
    )
    paste.add_argument("--record", action="store_true", help="also dump every window at each step")
    commands.add_parser(
        "record",
        parents=[common],
        help="connect, dump every window at each step, then disconnect and end CLICK",
    )
    tries = commands.add_parser(
        "try", parents=[common], help="ask CLICK's instruction dialogs whether they accept cases"
    )
    tries.add_argument(
        "cases",
        type=Path,
        help="the cases file, in JSON. The docstring of load_cases in this file gives its layout",
    )
    tries.add_argument(
        "--keep",
        action="store_true",
        help="save each accepted case's project into DIR/saves/ and decode it once CLICK ends",
    )
    tries.add_argument(
        "--wire",
        action="store_true",
        help="place each case in a rung of its own. An output instruction goes behind a "
        f"contact {WIRE_CONTACT}. A contact drives a coil {WIRE_COIL}. With --keep, also copy "
        "each accepted rung to the clipboard",
    )
    tries.add_argument(
        "--resume",
        type=Path,
        default=None,
        metavar="PREV_DIR",
        help="reuse the answers from the run in PREV_DIR and try only the cases it left",
    )
    tries.add_argument(
        "--stop-after",
        type=_positive,
        default=None,
        metavar="N",
        help="stop cleanly after N cases have been tried in this run",
    )
    tries.add_argument("--record", action="store_true", help="also dump every window at each step")
    imports = commands.add_parser(
        "import",
        parents=[common],
        help="import a nickname CSV into CLICK and read what CLICK stored",
    )
    imports.add_argument("csv", type=Path, help="the nickname CSV")
    imports.add_argument(
        "--each-row",
        action="store_true",
        help="then import each line after the header on its own, in a file with the header",
    )
    imports.add_argument(
        "--record", action="store_true", help="also dump every window at each step"
    )
    exports = commands.add_parser(
        "export-nicknames",
        parents=[common],
        help="export the nicknames through CLICK's File > Export > Nickname and describe the "
        "file's bytes",
    )
    exports.add_argument(
        "--import",
        dest="import_csv",
        type=Path,
        default=None,
        metavar="CSV",
        help="first import this nickname CSV, as the import command does",
    )
    exports.add_argument(
        "--write",
        type=Path,
        default=None,
        metavar="SCRIPT",
        help="before the export, run this Python script with the path of CLICK's SC_.mdb",
    )
    exports.add_argument(
        "--reopen",
        dest="reopen_export",
        action="store_true",
        help="after the export, save the project, open the save and export again",
    )
    exports.add_argument(
        "--offline",
        action="store_true",
        help="close Startup by Escape and never connect to the PLC",
    )
    exports.add_argument(
        "--open-first",
        action="store_true",
        help="after the import, save the project and open the save, before --write",
    )
    exports.add_argument(
        "--record", action="store_true", help="also dump every window at each step"
    )
    reads = commands.add_parser(
        "read-data", parents=[common], help="read the PLC's data values into a file"
    )
    reads.add_argument("--record", action="store_true", help="also dump every window at each step")
    pickers = commands.add_parser(
        "picker",
        parents=[common],
        help="copy SC_.mdb, open CLICK's Address Picker, send the keys, and copy SC_.mdb again once the picker closes",
    )
    pickers.add_argument(
        "--record", action="store_true", help="also dump every window at each step"
    )
    pickers.add_argument(
        "--key",
        action="append",
        default=[],
        dest="keys",
        metavar="KEY",
        help=f"a key to send to the grid or its editor: {', '.join(_VIRTUAL_KEYS)}, "
        "chars:TEXT (WM_CHAR), text:TEXT (WM_SETTEXT) or find:TEXT (the Find box, then "
        "Find). Repeat the option to send more keys",
    )
    pickers.add_argument("--ok", action="store_true", help="close the Address Picker by OK")
    pickers.add_argument("--cancel", action="store_true", help="close the Address Picker by Cancel")
    pickers.add_argument(
        "--offline",
        action="store_true",
        help="close Startup by Escape and never connect to the PLC",
    )
    reopens = commands.add_parser(
        "reopen",
        parents=[common],
        help="save, edit Project.ini, save, open that save and save again. Copy CLICK's files after each of these steps",
    )
    reopens.add_argument(
        "--ini-add",
        default=None,
        metavar="LINES",
        help="ASCII lines to add to the end of the project's Project.ini before the second "
        r"save. Separate them with \n (a backslash, then n) or with line breaks",
    )
    reopens.add_argument(
        "--record", action="store_true", help="also dump every window at each step"
    )
    news = commands.add_parser(
        "new",
        parents=[common],
        help="make a new project for a CPU through CLICK's new-project wizard, offline, and "
        "save it",
    )
    news.add_argument(
        "--cpu",
        required=True,
        metavar="MODEL|none",
        help=f"the CPU, by the model name that CLICK lists: {', '.join(CPU_MODELS)}. "
        f"{NO_CPU} makes a project with no CPU",
    )
    news.add_argument("--record", action="store_true", help="also dump every window at each step")
    draws = commands.add_parser(
        "draw",
        parents=[common],
        help="make a new project offline, build rungs in CLICK's ladder editor key by key, "
        "then check, save and decode it",
    )
    draws.add_argument("steps", type=Path, help="the steps (STEPS.json)")
    draws.add_argument(
        "--cpu",
        default="C2-03CPU",
        metavar="MODEL|none",
        help="the CPU, as for new (default C2-03CPU)",
    )
    draws.add_argument("--record", action="store_true", help="also dump every window at each step")
    return parser


def settings_from(argv: list[str] | None, environ: dict[str, str] | None = None) -> Settings:
    args = _parser().parse_args(argv)
    env = os.environ if environ is None else environ
    csv = args.csv if args.command in ("paste", "import") else getattr(args, "import_csv", None)
    return Settings(
        command=args.command,
        out=args.out.resolve(),
        csv=csv.resolve() if csv is not None else None,
        add_end=getattr(args, "add_end", False),
        each_row=getattr(args, "each_row", False),
        cases=args.cases.resolve() if args.command == "try" else None,
        steps=args.steps.resolve() if args.command == "draw" else None,
        keep=getattr(args, "keep", False),
        wire=getattr(args, "wire", False),
        resume=args.resume.resolve() if getattr(args, "resume", None) else None,
        stop_after=getattr(args, "stop_after", None),
        write=args.write.resolve() if getattr(args, "write", None) else None,
        reopen_export=getattr(args, "reopen_export", False),
        open_first=getattr(args, "open_first", False),
        offline=getattr(args, "offline", False),
        ini_add=getattr(args, "ini_add", None),
        keys=tuple(getattr(args, "keys", ())),
        ok=getattr(args, "ok", False),
        cancel=getattr(args, "cancel", False),
        cpu=getattr(args, "cpu", None),
        exe=args.click_exe,
        password=args.password or env.get("CLICK_RUNNER_PASSWORD") or DEFAULT_PASSWORD,
        user_type=args.user_type or env.get("CLICK_RUNNER_USER_TYPE") or DEFAULT_USER_TYPE,
        timeout=args.timeout,
        paste_timeout=args.paste_timeout,
        plc=args.plc,
        poll=POLL_INTERVAL,
        record=getattr(args, "record", False),
    )


@contextmanager
def _stdout_to_stderr() -> Iterator[None]:
    """Redirect stdout to stderr, both Python's ``sys.stdout`` and the process's fd 1.

    stdout must hold only the result. Output from other code that runs meanwhile (an ODBC
    driver's notice, a DLL) must not get into it.
    """
    sys.stdout.flush()
    try:
        saved = os.dup(1)
        os.dup2(2, 1)
    except OSError:  # No fd 1 (pythonw), or it cannot be duplicated
        saved = None
    try:
        with redirect_stdout(sys.stderr):
            yield
    finally:
        if saved is not None:
            os.dup2(saved, 1)
            os.close(saved)


def main(argv: list[str] | None = None, desktop: Desktop | None = None, **run_args: Any) -> int:
    settings = settings_from(argv)
    if desktop is None:
        from click_desktop import Win32Desktop

        desktop = Win32Desktop()
    with _stdout_to_stderr():
        result = Run(desktop, settings, **run_args).execute()
    print(json.dumps(result, indent=2), flush=True)
    return {"ok": EXIT_OK, "aborted": EXIT_ABORTED}.get(result["status"], EXIT_REFUSED)


if __name__ == "__main__":
    sys.exit(main())
