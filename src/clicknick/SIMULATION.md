# Simulation

Nothing loads this file automatically. The table in the root `AGENTS.md` says when to read it.

These notes cover `simulation_session.py` and the code that it drives: the simulation services
(`services/dap_service.py`, `services/sim_state.py`, `services/saved_states.py`, `services/program_carry.py`,
`services/link_annotation.py`, `services/program_stops.py`, `services/recordings.py`, `services/why_rungs.py`), the Simulator (`views/simulator_window.py`, `views/console_panel.py`, `views/why_popup.py`, `views/set_clock_dialog.py`,
`views/plc_data_dialog.py`) and the Dataview Editor's link to the simulation.

## Rules

- Send every change to the simulation's state as a console line (`DapService.console`). Add no structured DAP
  request for one. See "Commands".
- Desired state is what the user chose for the simulation: the switches, the forces and the bench links. Key
  it by CLICK address. It never holds a tag name.
- No thread but Tk's calls Tk: not `after`, not `event_generate`, not a Tk variable and not a widget. A Tk
  call from another thread waits until the Tk thread takes it. If Tk's loop stops first, as at
  `root.destroy()`, a call already waiting waits forever, and a later one raises after about a second.
  Meanwhile the thread reads nothing from pyrung, saves no recording and ends no process. So a worker thread posts its result to a
  `UiInbox` (`utils/scheduling.py`), and a pump on the Tk thread runs the posts in order.
  - The session's inbox pumps every `POST_PUMP_MS` (15 ms). `SimulationSession._post` posts to it, from the
    action worker, DapService's reader, the Modbus client's thread and the launch thread. A view posts to it
    with `post_to_ui`, as the Console does for the progress and the stop of a command.
  - `close()` closes the inbox. It runs the posts that came before, so a launch that ended just then still
    ends its stale process. It drops every post after that, and a post never blocks.
  - The Dataview editor has an inbox of its own for its Modbus client (`MODBUS_POST_PUMP_MS`, 20 ms), and
    the main window has one for the build thread (`ClickNickApp.post_to_ui`, 50 ms).

## Who owns it

- `ConnectionSession.simulation`, a `SimulationSession`, is the one home of the simulated PLC. It holds the
  pyrung DAP subprocess, its Modbus client, the switch, analog and force settings, and the saving of those
  settings (`services/sim_state.py`).
- It runs headless. `turn_on()` starts it, and opening the Simulator calls `turn_on()`. Only `turn_off()` or
  connection teardown stops it. The Start/Stop button beside the main window's Test legend calls `turn_off()`.
  Closing windows never stops it.
- ClickNick does not save the on/off state. At app start, nothing launches a subprocess or listens on port 502.
- The Simulator and the Dataview editor only observe the simulation. The Simulator's Console pane is
  `views/console_panel.py`. The Dataview attaches while the simulation serves Modbus. While the simulation is
  off, both windows stay open and offer Start.

## How ClickNick talks to it

- The session launches pyrung with `keepForcesOnRun`, so forces survive STOP -> RUN. The switch and analog
  patches go in the `mode run` line.
- ClickNick reads values over Modbus. Inputs (switch and analog patches), mode, speed, stepping, forces,
  links and program writes go over DAP, as console lines.
- The Data View reads and writes values over Modbus, with the same client as for a real CLICK. That client
  refuses an X write. The Simulator's Modbus server accepts one, as a CLICK does, so a client outside
  ClickNick can change an input. The Data View's Force column goes through the simulation.
- pyrung refuses every force on a system point (SC or SD), because the PLC writes it every scan. Only a patch
  writes there, where CLICK allows a write. So no panel offers Force on an SC or SD address
  (`sim_state.can_force`). The Data View makes that row's Force cell read-only. The I/O panel shows no SC or
  SD point.
- A frame is an update that pyrung sends about the mode, the scan, the forces and the links. Mode, speed and
  forces follow the frames, because the Console and agents can drive the same simulation. The last command
  takes effect.
- When the user acts on the panel, the session emits an `echo` event with the console line that it sent. The
  console pane shows the line as a comment. Only actions that reach a running simulation echo. Analog values
  echo once they settle. A button press does not echo.

## Commands

Every change that ClickNick makes to the simulation's state goes to pyrung as a console line:
`DapService.console(line)` sends a DAP `evaluate` request with the context `"repl"`. pyrung answers with a body
that holds the console's text in `result`, plus the same fields as the matching structured request, such as
`carried` for `reload` and `unreached` for `patch`. ClickNick reads those fields and parses no text. A refused
line changes nothing in pyrung, and `console` raises `DapRequestError` with pyrung's text. A refusal of a
force or a patch also carries a code: `unknown`, `unreached`, `duplicate`, `word image`, `bad value`,
`read only` or `bad link`. `DapRequestError.code` holds it, and `targets` holds the points that it names.
A refused `link` or `unlink` line has the code `unknown`, `invalid`, `read only` or `bad value`. ClickNick
undoes a refused link change whatever the code, and it reads no text. While a recording runs, pyrung
records the lines as if the user had typed them. It leaves out `continue` and `pause`, and it refuses
`reload`. "Recording what the user does" below says how the Simulator starts and saves a recording.

- The session builds each line once, sends it and echoes that same string (`_send`). The lines are `patch`,
  `force`, `unforce`, `clear_forces`, `mode stop`, `mode run` with its patches as JSON, `continue`, `pause`,
  `step`, `step N`, `run <time>`, `speed`, `rtc`, `link`, `unlink`, `restore`, `links bench on|off`,
  `links enable|disable` and `reload` with the write's plan as JSON.
- The console pane shows the echoes in the order that pyrung gets the lines. `_echo` queues each echo on the
  action worker, just before the job that sends the line, and the worker posts it to the UI thread. The worker
  posts the echo of the `reload` line itself, because it builds that line from pyrung's listing.
  `_change_links` posts the echoes of its link lines from the worker too, just before it sends them. A move of
  the switch from STOP to RUN or STEP posts the echo of each line as the worker sends it: `mode run` with the
  patches, a plain `mode run` if pyrung refused the patches, and `continue`.
- `_target` names a point in a line. It uses the tag name when the latest frame lists that name
  (`program_tags`), or the system tag's name on an SC or SD address. It uses the CLICK address otherwise.
  pyrung refuses a TagMap name that no rung names, but it resolves that name's address. The lines that the
  session sends on its own, after a launch (`_reapply`) and during a write, name every point by address.
- CLICK allows a space inside a nickname, and pyrung keeps it in the tag name. pyrung's console splits a line
  at every character for which `str.isspace()` is true. It does not split inside quotes, and it reads
  `"Start PB"` as the tag `Start PB`. `_target` returns the bare name. The session passes each tag name or
  address in a line through `name_word` (`services/tag_names.py`). `name_word` puts a name that holds whitespace
  in double quotes. pyrung's `quote_name` writes a name the same way. A link's enable keeps its `~` and its
  trigger outside the quotes: `~"Motor Run"` and `"Motor Run":2`. The JSON of a `mode run` line holds the bare
  name. CLICK forbids both quote characters in a nickname.
- The Simulator's right-click menu sends a `simplified` line to the Console. Its **Why** entry opens the Why
  popup, and the popup's **Ask in Console** sends the `why` line there. Both lines quote a name through
  `name_word`.
- A `run until` line reads an expression. pyrung's expression parser reads a bare tag name only if it starts
  with a letter or `_`. A bare name also ends at an operator such as `&` or `(`. So `expression_word` also
  quotes names such as `2ndPump` and `Fill(1)`.
- Console autocomplete (`services/console_completer.py`) writes each tag name through `expression_word` in an
  expression slot, and through `name_word` in a tag slot. If the user starts a name with a quote, autocomplete
  matches the text after the quote. The candidate that the user picks replaces the quote.
- `_command_value` writes a value as pyrung's console reads it back: `true`, `false`, a number, or text in
  quotes. A `link` line drops the spaces inside each response value, because the console splits a line at
  spaces. pyrung reads `2 s` and `2s` alike.
- All requests and lines go over the one DAP connection, and pyrung answers them in order. A `step N` or
  `run <time>` line waits with no time limit. pyrung answers nothing else until its scans end, so the session
  does not ask for the Modbus info meanwhile (`_scanning`). If pyrung exits, every request that waits fails
  with `DapUnavailableError`.
- A `stop` typed in the Console ends a panel `step N` or `run <time>`. The Console sends `stop` over the live
  socket, and pyrung answers it without waiting for the running line. The line then ends after its current
  scan. pyrung answers the line as a success whose text ends with ` (stopped)`, so the panel shows no error.
  The Console shows pyrung's answer to the stop, such as `Stop requested (step 1000).` If pyrung reads the stop
  before the line starts, it answers `Nothing running.`, and the line runs to its end.
- RUN -> STEP sends `pause`. pyrung finishes the running scan first, so the PLC stops between scans, as a CLICK
  does. A plain DAP `pause` request stops partway through a scan.
- `continue`, `pause` and a single `step` go without waiting for the answer, so a refusal such as
  `Already running` shows nothing.
- The requests that only read stay structured: `pyrungListForces`, `pyrungListLinks`, `pyrungModbusInfo`,
  the tag reads, `launch` and `disconnect`.

The Console pane sends its own lines through pyrung's live socket (`pyrung.live.send_command`), not over DAP.
pyrung's `split_commands` splits a line into its commands (`ConsolePanel._submit_command_text`), so a `;` in
quotes or in a `#` comment starts no command. The pane's `autoreload`, `replay`, `record` and `reload` refusals
rely on that split.

## The PLC's clock

- `SimulationSession.set_clock` sends an `rtc 2026-12-31 23:59:50` line, always with the date and the time, so
  a recording replays to the same date. pyrung answers with a frame, in STOP too.
- `SimulationSession.clock` reads the `rtc` field of the latest frame. Do not read SD19 to SD26 for it. They
  change only when a scan runs, so in STOP they do not show a time that the user just set.
- The clock runs only while scans run. A `reload` keeps it. A new process starts it at the date and
  time in the PLC data file, or at the computer's time if the file does not hold a whole date and time.
- The toolbar shows the clock only while the program uses one of its addresses (`is_clock_tag`). The frames do
  not list the names of system tags, so `refresh_layout` looks for them in the workspace's analysis. After a
  CLICK save, that can be the program that the user has not written yet.

## The Why popup

`SimulationSession.ask_why` sends a `why` line on the action worker and reads the `why` field of the answer.
It does not echo the line, because the line changes nothing. `services/why_rungs.py` matches the answer to
CLICK's rungs, and `views/why_popup.py` draws them.

- The user opens the popup from a point's right-click menu, or with **Why...** on the toolbar. The popup's box
  (`widgets/tag_input.py`) asks about any address, because the panel shows only inputs, outputs and analog
  channels. `SimulationSession.find_address` finds the address of what the user typed. The box offers only
  names that have a CLICK address (`addressed_tags`). pyrung also knows names such as a timer's `_TT`.
- The session keeps the rungs that it read for one program (`_running_program`). A write changes that program,
  and so does a reload by another client, which `DapService.other_reloads` counts from the frames' `source`. A
  question waits behind a write on the action worker, so the new program answers it. The session drops that
  answer and asks again. It answers a double-click with a sentence, because the traced scan ran the old program.
- The popup first draws only the rungs that write the address (`WhyRung.direct`). `leads_to` in pyrung's entry
  names what the rung leads to. In pyrung's example programs, that is one rung for most addresses, and up to 102
  for the whole answer. A button shows the rest. If the scan did not reach a rung that writes the address, the
  calls of its subroutine and the returns in it are direct too, because only they say why.
- pyrung sends no value for an address that no rung uses. The heading then shows only the address.

- pyrung sends one entry for each rung, or branch of a rung. An entry has tag names, a source line and flat
  lists of contacts. It has no CLICK rung number and no grid cell.
- The `# Rn` marker at the entry's source line gives the rung number. Do not use pyrung's `rung_index`, or the
  `r7` in its text. pyrung counts a For loop as one rung. CLICK counts the For, each rung in the loop and the
  Next. The generator writes no marker inside a loop, so `_loop_spans` counts the statements of the body, and
  checks that CLICK's Next follows them.
- A rung can hold the same contact twice with two states, when a coil between two branches changes the tag. So
  a contact takes its state only from an entry whose output it feeds (`output_rows`). A contact that feeds no
  output of the answer has no color.
- pyrung sends an entry for the For, and one for each instruction directly in the loop's body. All of them have
  the same `rung_index`. Each has its own source line, and shows the last pass that reached it.
- The rungs come from the workspace's `csv/`. They are the rungs of the simulation only while the workspace
  holds the program that it runs (`_runs_workspace_program`) and nobody edited `src/plc`. `ask_why` reads them
  once for each program, at the first question, and checks again after the read. Otherwise the popup shows
  pyrung's text and says why.

- A double-click on an address in the popup asks about it (`address_spots` in `ladder/drawing.py` says what
  is under the pointer). That question names the scan of the answer on screen (`why Motor@12`), so a whole
  trace is about one scan. **Back** shows the saved answer again and asks nothing. **Refresh** asks about the
  last scan.
- The `crumb` of the answer's `effect` names the scan that set the value (`WhyAnswer.since`). **Show scan** asks
  `why` about that scan, as a trace does, so the popup needs no `cause` question. pyrung names scan 0 if its
  history does not hold the change. The popup then names no scan.
- pyrung numbers the scans from 1 again when the PLC goes from STOP to RUN. `why Motor@12` then answers about
  another scan 12, with no error. So `ask_why` stores with each answer the launch, the program and the run
  (`DapService.runs`). If one of them changed, it refuses the question and says to click Refresh.

## Bench links and names

- A bench link is feedback wiring that the user adds in the Simulator and the program does not declare
  (`sim_state.BenchLink`, keyed by feedback address). Bench links are desired state, like forces. ClickNick
  saves them. It applies them again over DAP after every launch, until the user removes one. It adopts them
  from the simulation when a frame's `linksRevision` changes, because the Console can edit them too.
- "Save to project" in the Simulator window writes the link into the feedback's comment through the store
  (`services/link_annotation.py`). It does not remove the bench link, and ClickNick keeps applying it. After a
  Sync and a rebuild, pyrung drops the bench copy, because the program declares the same link.
- pyrung reports tag names. ClickNick maps them with the names of the program that the simulation runs
  (`_tag_maps`). Those are the workspace's `project_tag_to_addr_key`, which the session takes at launch and at
  each write. So a rename in CLICK does not move desired state until that program is written.
- When the session loads its saved settings, `load_state` skips and lists each force whose key is not a CLICK
  address, and each bench link whose key is not an address or whose value does not parse. The session reports
  each one as an error.

## Bench links on an address that no rung uses

- The Simulator draws every point the same way, and every action works on every point. A link drag can start
  and end on any point.
- pyrung reaches a slot that a rung reaches only through a range. With pyrung 6f1a009, X005 in
  `pack_bits(X003..X010, DS1)`, in the form that ClickNick generates, takes a patch, a force and a bench link.
- pyrung refuses a force or a link on an address with the code `unknown` in two cases. One is a program with
  no TagMap: `Unknown tag 'X002' (address X002 is not mapped to a tag)`. The other is an SC or SD address
  that pyrung does not model. The Console's `why` answers for any address. `simplified` refuses
  an address that no rung uses.
- pyrung keeps a bench link or cut with an end that no rung uses in its table of waiting links, keyed by the
  feedback's address. The link does nothing, and the program's own wiring runs on the feedback. pyrung
  applies a bench link when a reload brings in rungs that use both ends. It applies a cut only when the new
  program links the feedback. When a rung of the new program uses the feedback and the program does not link
  it, pyrung drops the cut as `unlinked`, and the notice says so. It answers the `link` or `unlink` line
  with `waiting` set, the code `unreached`, `end` (`feedback`, `enable` or `both`) and the feedback's
  `address`. A waiting link is a success, so ClickNick shows no error. A link line that makes a waiting link
  run answers with `waiting` false. A `restore` line removes a waiting link, and `links enable|disable`
  switches one.
- Every frame lists the waiting links in `waiting.links`, as `{feedback, address, end}`. The link listing
  (`pyrungListLinks`) has a bench row for each, with `waiting` set, the enable as a CLICK address and
  `active` false. Every row gives its feedback's address in `address`. The answer to a reload has a `carried`
  entry with `waiting` set for each link or cut that waits after it.
- `DapService.waiting_links` is the one copy of that table in ClickNick, keyed by address. The thread that
  reads pyrung's messages updates it from each frame, each listing, each reload answer and each answer to a
  `link`, `unlink` or `restore` line, in the order that pyrung sent them. So the marks always match pyrung's
  last word. The session's `waiting_links` maps each address that is also in its bench links to the end that
  waits.
- The session keeps a waiting link in its bench links like any other link. It sends every link line, makes
  no decision about which link waits, and keeps no copy of its own. `_on_links` adopts the waiting rows with
  the rest, so a listing keeps a waiting link. `links` marks a bench row `waiting=True` when its feedback is
  in `DapService.waiting_links`. Saving, restoring and undo after a refused change treat a waiting link like
  any other link. After a launch, `_reapply` sends each saved link again by address, and pyrung makes it
  wait again.
- The I/O panel draws a grey dashed ring around the switch of an input whose bench link or cut waits. Like
  the ring of a cut, it does not show while bench wiring is off. An analog input says `waiting` beside its
  value. The **Wiring** menu shows the link as `bench, waiting`. The tooltips and the link dialog say which
  end no rung uses yet (`sim_state.waiting_link_text`).
- A listing can predate a link change. pyrung answers it, and the user changes a link before ClickNick
  reads the answer. `_change_links` counts the changes (`_links_edits`), and `_fetch_links` passes the count
  from when it asked to `_on_links`. If the count has moved, `_on_links` only shows the rows. It does not
  copy them into the settings, and the next frame asks for the links again.
- A write plans only the links that run. pyrung keeps each waiting link at its feedback's address. When the
  new program does not use an end of a running link, pyrung keeps that link waiting at its address too.
  ClickNick adopts each one by address from `carried` and sends no link line. A feedback keeps one link: when
  a waiting link and another link reach the same feedback, pyrung drops one as `conflict`, and the notice
  shows pyrung's note.

## A switch on an address that no rung reaches

- Switch and analog values stay in the desired state on any address and go with every patch. pyrung patches
  the points that a rung reaches and lists the rest in the answer's `unreached`. That includes an address
  that the TagMap does not map. pyrung also lists a point that it does not know, such as a typo, in
  `unknown`. pyrung refuses a `patch` or `mode run` line only when no rung reaches any point in it. The code
  is then `unreached`, or `unknown` when pyrung knows none of the points.
- `_patch_inputs` sends the patch of a switch, a button or an analog value, and the inputs after a write. It
  shows no error for a refusal with the code `unreached` or `unknown` (`_reached_none`). Any other refusal
  raises, and its error is shown.
- The switch to RUN, a launch in RUN or STEP, and Stop and Write send `mode run` with the patches
  (`_enter_run`). When pyrung refuses that line with `unreached` or `unknown`, `_enter_run` sends a plain
  `mode run`. When the user moves the switch, the console pane echoes both lines.
- The switch, its shown position and the saved setting stay. The session remembers no skipped address, so
  the next patch sends it again. After a write whose program reaches it, the next patch applies it. In RUN
  and STEP, that is the patch that the write sends after the reload.

## Waiting forces

- pyrung keeps a force on an address that no rung reaches in a table of waiting forces. The force holds
  nothing. It applies when a reload brings in a rung that reaches the address. pyrung answers the `force`
  line with `waiting` set and the code `unreached`, and ClickNick shows no error.
- Every frame lists the waiting forces in `waiting.forces`, as `{address, tag, value}`. `trace.forces` never
  lists them. The answers to `force`, `unforce`, `clear_forces` and `mode` list them all in
  `waitingForces`, and the answer to `pyrungListForces` lists them in `waiting`. The answer to a reload has
  a `carried` entry with `waiting` set for each force that waits after it.
- `DapService.waiting_forces` is the one copy of that table in ClickNick. It is keyed by address, or by tag
  name for a tag with no address. The thread that reads pyrung's messages updates it from each frame and
  each such answer, in the order that pyrung sent them. So it is right after a write in STOP too. There
  pyrung sends the reload's frame while the write is in flight, `_on_frame` skips that frame, and no other
  frame follows. `list_forces` returns the held forces and the waiting ones apart
  (`ForceListing`).
- The session keeps a waiting force in its desired forces like any other force. `_on_frame` adopts the held
  forces and the waiting ones together, so a frame keeps a waiting force. The session's `waiting_forces`
  reads `DapService.waiting_forces` and lists the addresses that are also in its forces. Saving, restoring
  and undo after a refused change treat a waiting force like any other force. After a launch, `_reapply`
  forces it again by address, and pyrung makes it wait again.
- The I/O panel draws the padlock of a waiting force as a dashed outline, filled with the card's color so
  that a click anywhere on it releases the force. The Forces menu adds `waiting` to its entry, and the
  Forces button shows how many forces wait, as `Forces (2, 1 waiting)`. In the Data View, the Force cell
  ends in `(waiting)` in grey, and the row gets no force color. The tooltips and the cell's note say that no
  rung in the simulation uses the address yet.
- When pyrung's answer to a `force` line has `waiting` set, the session emits `desired`, so the views mark
  the force before the next frame. The marks go once pyrung reports that the force applies.
- A write plans only the held forces. pyrung keeps each waiting force at its address. When the new program
  does not have a forced tag, or no rung of the new program reaches it, pyrung keeps the force waiting at
  the tag's address. `carried` reports that force with `waiting` set. ClickNick adopts it by address and
  does not force the address again. When a rung of the new program reaches a waiting force's address, the
  force applies, and `carried` reports it with `waited` set.
- STOP -> RUN keeps the waiting forces, because the session launches pyrung with `keepForcesOnRun`. A launch
  starts with none, and `_reapply` sends them again.

## Restoring saved settings

- The session applies the saved switches, analog values, forces and links at launch, whatever the hardware.
- `_restore_when_known` trims only the analog values, to the DFs that an installed analog input has. Only a
  module assigns a DF to an analog input, so it waits for a hardware configuration with a CPU that it could
  read. It does not wait for a build. Until then nothing is trimmed, and the saved `modules` stay in the file,
  because `_save_now` writes `modules` only with a CPU.
- If Project.ini lists a module that ClickNick does not know, the session does not know that module's analog
  inputs. Nothing is trimmed then, and `_save_now` does not write `modules`. The panel shows the modules that
  ClickNick knows. `layout_error` names the unknown module, and the Simulator shows it as a banner when the
  panel has a CPU card. Without a CPU card, the Hardware card shows it.
- Nothing trims a switch, a force or a bench link. A switch on an X address that no module provides stays.

## Writing a changed program

The workspace is the pyrung project that ClickNick generates from the connected CLICK project.

- pyrung's autoreload is off. A changed program reaches the simulation only when the user writes it. Two events
  offer a write as `program_change`:
  - A new analysis generation. That is a CLICK save, or "rebuilt" when the save count did not move, as after
    Reload from CLICK or a Sync.
  - An edit to the workspace's `src/plc` (`PlcSourceWatch`, checked on the 2 s watch tick).
- In RUN, the offer is **RUN Time Edit** or **Stop and Write**. RUN Time Edit reloads and continues, and values,
  timers and forces stay. Stop and Write reloads, goes to STOP and goes to RUN again in the same process. pyrung
  then keeps the retentive values and forces and clears the rest.
- In STOP or while stepping, the offer is **Write**. Values and mode stay.
- A Console `reload` writes for the current mode. The Console pane refuses `autoreload`.
- An agent on `pyrung live` can still reload, or change forces and links while a write runs.
- A build that fails is a notice, and the old program keeps running.
- When a build finishes for the program that the simulation already runs, no write is offered. This happens
  after a Sync, or a Reload from CLICK, that leaves the program as it was. The program is the same when its tag
  names, `src/plc` and `run.py` are the ones that the session read at the launch or the write
  (`PlcSourceWatch.same`). A file that could not be read at either time proves nothing.
- The watch tick and each frame compare a build once (`_examine_build`). `program_change` only reads the result.
  It offers nothing for a build that has not been compared yet.
- One check says whether the workspace's program can run (`_workspace_problem`). It needs a conversion that
  succeeded, a current workspace, a `run.py`, and no empty stand-in rung (`_stand_in_reason`). Start, a write
  and Restart all use it. If it refuses a write or a Restart, the simulation keeps running and a notice says
  why. A rung that the workspace holds as pyrung's `undecoded()` or `as_drawn()` marker does not refuse. See
  "A program that stops at a marker".
- A write (`_write_program`) is one job on the action worker. The Console refuses commands until the write is
  answered. No write is offered while a Console command runs. The Restart button is disabled until the write is
  answered, and `restart()` refuses with a message meanwhile.
- Console commands run through `run_console_command`, which counts each command in flight until it returns. So
  closing the pane in the middle of a command does not hold writes back. While that count is above zero
  (`console_busy`), every pane shows busy and offers Stop. The offer to write says that a Console command is
  still running.

## A program that stops at a marker

When ClickNick cannot read a rung from CLICK, the workspace holds pyrung's `undecoded()` marker in its place.
Inside a For loop, and for a `next()`, it holds an empty stand-in rung instead (`is_stand_in`). When CLICK's
Syntax Check refuses a rung, the workspace holds pyrung's `as_drawn()` marker, with the rung's rows. A refused
rung inside a For loop fails the build.

- pyrung leaves out every rung after a marker in the same main program or subroutine. The simulation runs the
  program up to the marker. After `undecoded()`, the PLC runs the rest. When any stop is `as_drawn()`, the
  notice says nothing about the PLC, because CLICK does not write a project with such a rung to the PLC. The
  PLC runs the program that CLICK wrote to it before.
- A stand-in refuses the launch, a write and a Restart. The simulation would run the empty rung and look
  right. `stand_in_findings` reads the workspace's `csv/` to tell a stand-in from a marker, because both come
  with the same finding in `legacy_encodings.json`.
- The session keeps the markers of the program that runs (`_program_stops`). The user can edit `src/plc`, so
  they come from the source that pyrung loads, not from the analysis build of CLICK's save. A launch and a
  write each read them (`read_program_stops`, `services/program_stops.py`) on a thread beside pyrung's load
  (`_StopsRead`). A process of its own imports `plc.main` and lists its markers, as `clicknick-cli check`
  does. So the app never imports the workspace's code. pyrung's DAP prints its own notice only as Console
  text, and that text names a subroutine by pyrung's name. Like `PlcSourceWatch`, the read sees `src/plc` as
  it was at the launch or the write. A later edit is offered as a write.
- The worker writes its answer to a temporary file, because the workspace's source may print to stdout.
- The read takes about as long as a Python start that imports pyrung, near 0.8 s. A launch hides it behind
  pyrung's own start. A write waits for it, and pyrung's reload alone takes a few hundredths of a second. So a
  write does not read again while `src/plc` and `run.py` match the snapshot that the last good read took
  (`_stops_reading`, `PlcSourceWatch.same`). It keeps those stops. A launch always reads. A build of a CLICK
  save that replaces `src/plc` makes the write after it wait for the read.
- If the read fails or times out, the session keeps the stops that the program had. If it had none, it uses
  the markers of the latest build (`AnalysisService.program_stops`). It sends the failure as an error, and
  the Simulator shows that as a banner. pyrung imports the same source, so its launch or write usually fails
  too.
- `stop_notice` names each program and CLICK rung where the program stops. For `as_drawn()` it also gives
  CLICK's reason and error. The Simulator shows it as a banner.
  The banner has no Dismiss button. It stays while the program runs. The session also sends the notice to the
  Console at each launch, and after a write that changes the rungs.
- The panel shows the X and Y points that the latest build uses (`_used_io`), plus every point of an
  installed module. That build leaves out the rungs after its own markers, so a point that only those rungs
  use drops off the panel. Until the next write, the build can differ from the program that runs. So the
  notice says only that the panel can leave out such a point. ClickNick does not mark such points. It would
  have to read the program's CSVs again to list them, and the Simulator draws every point the same way.

## Carrying forces and links

The write reads pyrung's force and link listing. That listing is the truth, whatever the Console did since the
last frame. `plan_carry` (`services/program_carry.py`) decides each entry's name in the new program. One
`reload` line takes the plan (`CarryPlan.as_dap()`) as JSON, and leaves out each empty table. pyrung first
pauses a running continue, keeps the mode, and places each entry. An entry that the plan leaves out keeps its
name. That is an entry that the Console added after the listing.

- A bench link follows its names while they exist. The notice says when one now sits on another address.
  Otherwise the link stays on the address under its new name. When two links land on one feedback, the plan
  keeps the one that followed its name and drops the other.
- A force stays on its address under the new name on a pure rename. An unnamed address that gains a nickname
  counts as a pure rename. A force whose name now sits on another address stays only on X, Y or an analog
  channel's DF. On internal memory the plan releases it.
- A link that the program declares and runs (`declared`) follows its feedback's name while the new program
  declares a link on that name. The plan reads the declared links from the workspace's `csv/nicknames.csv`
  (`linked_feedbacks`). When the name is gone, or sits on an address with no declared link, the link's coil
  carries on at its address under the new name.
- A bench link or declared link that moves keeps its coil's state, so a timer part way through carries on.

The offer lists releases, drops and moves before the user writes. After the reload, pyrung's report
(`carried`) is the truth. ClickNick adopts the entries that pyrung placed, by address. The notice
(`CarryPlan.written`) keeps the plan's notes for the entries placed as planned. It also says why pyrung could
not keep any other entry. It does not list a drop that loses nothing, such as a link that the program now
declares.

Suppose a write is answered after another build started. The session keeps the old names and offers the change
again. No build counts as run until the next write or launch, because nobody knows which program pyrung read.
The switch shows the position that it had until the write is answered.

## When a write fails

- A reload that fails changes nothing in pyrung. The old program keeps running with its forces and links. A
  write made in RUN sends continue again, because pyrung may have paused. **Restart** is added to the offer.
  Nothing falls back to releasing and sending entries again around a plain reload.
- Suppose pyrung never answers a reload. ClickNick then sends nothing by name, because nobody knows which
  program runs, and it offers Restart. Its notice says that the simulation may be paused, and it names what the
  plan releases. The switch position stays the user's (`_position_held`). So Restart starts in that position,
  and the write offered is for that position, until the user moves the switch.
- If ClickNick's own code raises during the write's job, the write still ends, and `_writing` goes back to
  False. Before pyrung answers the reload, the write fails with the message of a refused reload. The
  simulation still runs the previous program. After the answer, the
  simulation runs the new program, but ClickNick does not know where the forces and links went
  (`_write_unread`). The message says so, and the switch position stays the user's (`_position_held`). Both
  cases offer Restart.
- The action worker (`_SerialWorker`) runs the next job after a job raises. The session shows the error as a
  message.

## Restart

**Restart**, which is also on the toolbar, launches the simulation again on what the workspace holds now. It
starts from power-on values or the PLC data file, with the same desired state and switch position. These events
do the same:

- Start.
- A change to the PLC data file while a simulation runs.
- A change to the Modbus port.
- A later build that converts, when the simulation failed to start (`_follow_program`).

A PLC data file change and a Modbus port change wait (`_restart_due`). If one is seen during a write, the
relaunch comes once the write is answered, unless the simulation relaunched meanwhile. If one is seen while a
build runs, the relaunch comes once the build ends.

When you pick the PLC data file, when the watch tick sees it change, and at Start when it changed since the
last read, the session sets the switches and analog inputs from it (`_adopt_snapshot`). A Restart reads it
only through Start, when it changed. pyclickplc raises `PlcDataReadError` when it cannot tell what some Text
addresses hold. The error's `values` has every other address, and its `addresses` lists the unclear ones. The
session sets the switches from `values`. Once the next launch succeeds (`_on_launched`), the session's notice
names `addresses`, as an error message. A launch that fails shows no such notice. At launch, pyrung 0.17.0
skips the same addresses and loads the rest. It names them in an `output` event and in the launch response's
`skippedAddresses`. The session ignores both, so you read only ClickNick's notice. The session leaves any
other failure to read the file to pyrung's launch, which reports it.

`start()` records the file's modification time and reads a changed file into the switches
(`_plc_data_changed`). So the next watch tick does not restart the simulation a second time. When the user
saves the file again, the watch tick restarts the simulation from it.

A workspace move relaunches through `relaunch`, without Restart's check. So it stops the running simulation
even when the moved workspace cannot run. It waits out the build.

After a launch, `_reapply` sends every entry, even when one goes unanswered. An unanswered entry stays set and
is reported. An unanswered link listing is asked for again on the next frame.

A failed DAP request undoes the user's action only when the simulation that was asked refused it. It does not
undo the action when the simulation has since stopped or restarted (the token check) or never answered
(`DapUnavailableError`).

## Recording what the user does

pyrung records the console lines that it gets between `record <action>` and `record stop`, and the scans
between them as `run N` lines. `record save [file]` writes the recording as a `.rec` file. With no file, it
writes `<action>.rec` in the program's folder, which is the workspace root. pyrung reads a relative file from
the program's folder too, and it replaces a file that is there. A recording lives only in the pyrung process.

A recording starts with lines that pyrung writes at `record`: the mode, `clear_forces`, a `start: patch` line
with each tag that differs from its power-on value, the queued patches, the forces and the bench links. When
the bench wiring is off, the last of these lines is `links bench off`. A replay sets those first. So a
recording holds the switches, analog values, PLC data file values, forces, bench links and CPU mode that the
Simulator had at Record. The answer to `record save` ends with a line "The replay cannot restore ..." when
pyrung cannot write some of that state, such as a counter's last input.

- A recording goes only in a durable workspace, in its `tests` folder. A build never replaces `tests`, and
  ClickNick deletes the temporary workspace when CLICK closes. `recording_refusal` says why a recording
  cannot start: CLICK never saved the project, so it has no Project.ini (`project_saved`), or the project is
  on the temporary workspace. A saved project with no PLC name is on the temporary workspace too.
- The Simulator's **Record** button calls `SimulationSession.start_recording`, which sends
  `record recording` (`RECORDING_NAME`). The button then reads **Stop recording**. On the temporary
  workspace of a saved project, Record opens Workspace setup instead, through the `open_workspace_setup`
  callback that the app passes to the window. Workspace setup asks for a PLC name if the project has none.
  Record records nothing, and a note says to click Record again once the PLC has a workspace. On a project
  that CLICK never saved, `start_recording` refuses with an error message.
- Stop recording calls `stop_recording`, which sends `record save "<path>"`. That line stops the recording
  and writes it. `recording_path` is the path: `services/recordings.py` picks a free name in the `tests`
  folder of the workspace that the recording started in (`_recording_dir`), such as `recording-2.rec`, so a
  later recording never replaces an earlier one. The pairing may change while the recording runs, and the
  recording still goes with the program that it ran. `recordings.py` replaces each character that Windows
  refuses in a file name, because a Console `record <action>` may use any, and it adds `_` to a device name
  such as `con.x`, with the check that `workspace_mirror.py` uses for folders.
  pyrung's answer names the file and says what the replay cannot restore. The answer becomes the notice, so
  it reaches a user whose Console is hidden. If the notice changed after the save was asked for, the answer
  is only a message, so it does not replace the newer notice (`_show_saved`). If pyrung refuses the save,
  it still holds the recording, and the session's message says to type `record save "<file>"` in the
  Console.
- The Console pane refuses a `record <action>` line with the text of `recording_refusal`. It does not open
  Workspace setup. It sends `record stop` and `record save` to pyrung. ClickNick does not check the file of
  a `record save <file>` that the user types, because the user chose it.
- pyrung's frames do not say whether it records. So `SimulationSession.recording` follows the lines that it
  sees: the session's own lines, and the Console's lines through the function that `follow_console`
  returns. The Console pane gets that function when it sends a command, so an answer that comes after a
  Restart changes nothing. A Console line that pyrung answered as a success sets the name from
  `record <action>`, and clears it on `record stop` or `record save`. After a Console `record stop`, pyrung
  holds the recording unsaved, and its answer says that `record save` writes it. The session does not see a
  recording that `pyrung live` starts from outside ClickNick.
- The session refuses to write the program while a recording runs, as pyrung refuses `reload`.
  `program_change` says so.
- When the simulation stops while a recording runs, for a Restart, Turn Off, a relaunch or the end of the
  connection, `_stop_dap` saves the recording to `recording_path` before it ends the process. Nothing waits
  for pyrung on the Tk thread, and nothing in the save waits for Tk, so the save ends even after ClickNick's
  window has closed. `_stop_dap` works in this order:
  1. It sends pyrung's `stop` line with no wait. pyrung answers `stop` on its reader thread and ends a
     `step N` or `run` that holds its answers. The scans that ran stay in the recording. With nothing
     running, `stop` changes nothing, and a recording does not hold it.
  2. It queues one job on the action worker. The job sends `record save "<path>"`, which waits at most
     `RECORDING_SAVE_TIMEOUT` (5 s), and then terminates the process. Of the lines that the worker holds for
     that process, it sends only the `record` lines first (`keep=True`). `_submit` skips every other line
     whose simulation has stopped, so a switch flipped just before Restart is not in the recording. Record
     or Stop recording followed at once by Restart still ends with the recording saved, or with a message
     that says why not.
  3. The answer becomes the notice, after the text "The recording ended with its simulation."

  The next launch calls `_wait_for_stop` before it starts pyrung, because the old process holds the Modbus
  port until it ends. It waits at most `STOP_WAIT_S` (16 s), then terminates the old process itself, and a
  save still in progress fails with a message. A launch that a Turn Off, a close or another Restart made stale
  during the wait starts nothing. `close` returns at once. It starts a thread that is not a daemon and runs
  `_wait_for_stop`, so Python waits for the save before it exits. The save and the end of the process
  usually take under a second. They wait at most about 19 s (16 s, then up to 3 s for the process to end).
  The user checks in `tests/user_checks/test_simulator_record.py` time both. A Console `record` line goes
  over the live socket, outside the worker, so one sent just before Restart can reach pyrung after the save
  and be lost. After a crash, or when the recording started without a durable workspace, the recording is
  lost, and the session's message says so.
- The workspace's `tests/conftest.py` loads pyrung's pytest plugin, which replays every `.rec` file that
  pytest collects. A replay loads the program afresh, then runs the recording's first lines. So a recording
  in `tests` is a test of the workspace, and a build never removes `tests`. A plain `uv run pytest` in the
  workspace also collects a `.rec` at the root, such as the one that a Console `record save` with no file
  writes.
  pyrung writes the `# program:` line relative to the recording's folder, so a recording that the user moves
  to another folder fails to find its program. `tests/test_simulation_recording.py` replays a saved recording
  in a real workspace.
- A recording holds tag names, because the session's lines name a point by its tag name when the program has
  one. Nothing rewrites a recording when a nickname changes. After the next build, its replay fails at the
  first line that names the old nickname, such as `Unknown tag 'Old_Name'.`

## Saved states and the remembered PLC data file

- With a durable workspace, **PLC Data... > Browse...** opens `SaveStateDialog` for a file from outside the
  workspace. A file in the workspace, or any file without a durable workspace, loads at once. A temporary
  workspace has no Save, because CLICK deletes its folder.
- `services/saved_states.py` holds the file names, the copy, the `.md` note and the prompt. A save never
  overwrites a file. If the name is taken, it adds `-2`, `-3` and so on. Esc or closing the dialog loads the
  picked file where it is.
- The dialog reads the durable workspace and the PLC name through getters that `ConnectionSession` passes in
  (`workspace_dir`, `plc_name`). The session keeps no copy of either.
- In a durable workspace, `simulator.toml` names the PLC data file that the session loaded last (`plc_data`),
  and the file's modified time when the session last read it (`plc_data_mtime`). It names a file in the
  workspace relative to it, and any other file by its absolute path. The settings in `%LOCALAPPDATA%` do not
  record a PLC data file.
- When the project switches to another workspace, the session loads the settings of that workspace, or starts with
  none if it has none. It keeps the settings in memory only when they move: from `%LOCALAPPDATA%` into a workspace
  that has none, or with the folder of the workspace. Move or Rename... says so (`moved=True`). If the user moved
  the folder in File Explorer, `_is_moved_workspace` tells, so a change that could not be saved is not lost.
- When the session reads the settings, it starts from that file. If the file's time is the one in the
  settings, the next start leaves the switches as the user left them. If CLICK wrote the file again while
  ClickNick was closed, the next start sets the switches from it, as a change seen by the watch does.
- If the file is gone, the session starts without it and removes it from the settings. Its own banner
  (`plc_data_missing`) says so until the user dismisses it or loads another file. No other notice replaces
  it, because it has its own banner. It shows once, because the session removes the file from the settings.
- **PLC Data...** is a menu. Each time it opens, it lists the saved states again from `list_saved_states()`,
  grouped by the kind in each `.md`, newest first. A `.csv` is listed under "Other" by its file name when its
  `.md` is missing or cannot be read, or when the `.md` lacks a known kind or a name. A `read` time with a
  time zone is converted to local time. A `.csv` whose entry cannot be built is left out, and the rest of the
  menu stays. If the listing raises anyway, the menu still offers Browse.... Choosing an entry calls
  `_open_plc_data()`, as a file picked with Browse... does. The file is in the workspace, so no dialog opens.
  The Copy prompt for AI submenu lists each state whose kind has a prompt. Without a durable workspace, the
  menu has only Browse....
- The copy runs on the Tk thread. A slow USB stick freezes the window until the copy ends. Checking that the
  remembered file exists can block too, when it is on a mapped drive that is gone. The menu also reads
  `tests/data/` on the Tk thread each time it opens. It reads only the first 40 lines of each `.md`, so a
  large note does not stall it.
