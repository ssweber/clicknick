# Tests

The root `AGENTS.md` says how to run the tests.

The tests live in `tests/`, with `tests/ladder/`. pytest's `testpaths` lists `src` and `tests`, and
`python_files` is `*.py`. So pytest also imports every module under `src`, but `src` holds no tests.

A test never writes to the real `%LOCALAPPDATA%\ClickNick`. `conftest.py` points `LOCALAPPDATA` at a temp folder for every test, and a session guard fails the run if a file in the real folder changes.

A test file that runs real pyrung uses the `tk_garbage_collected` fixture in `conftest.py`. Without it, Python can
collect a Tk variable on DapService's reader thread, and a request to pyrung can then time out.

## Core data tests

- `test_address_store.py` covers edit sessions, undo and redo, dirty state, no-op edits, base and overlay
  merging, Discard, observers, system nickname validation, external database updates, derived-state
  regressions, Sync refusing rows with errors, `loaded_with_error` across reloads, Sync against a live database
  and the sync listeners. The cascades are tested in `test_store_cascades.py`.
- `test_store_oracle.py` runs random sequences of edits, undo, redo, Discard, Sync and CLICK writes. The kept
  state must equal a full rebuild from the same inputs, and each edit must follow the cascade rules.
- `test_store_cascades.py` tests the block tag and Retentive cascades: the T/TD and CT/CTD pairs, and open and
  close tags renamed in place.
- `test_store_boundaries.py` checks three source rules. Only the store writes its layers. Nothing outside the
  store uses `_current_session`. `services/`, `data/` and `simulation_session.py` never import tkinter. A fourth
  test checks that the layer-write detector catches each form of write.
- `test_pyrung_surface.py` checks that ClickNick imports pyrung only from its public modules: `pyrung`,
  `pyrung.click`, `pyrung.validation`, `pyrung.live` and `pyrung.circuitpy`. It reads every import in `src`,
  `tests` and `devtools`. It also reads the `from pyrung... import` and `import pyrung...` lines in program
  text inside a string, and any other string that names an internal pyrung module, such as a
  `monkeypatch.setattr` target. Each name must be in its module's `__all__`. `USED_NAMES` lists every pyrung
  name that ClickNick uses. If a pyrung release drops one of them, this test fails. A test checks that
  `USED_NAMES` lists exactly the names that the code imports. When you import a pyrung name or stop using one,
  change `USED_NAMES` to match.
- `test_data_session.py` tests the window lifecycle and the save prompts when data is closed or replaced.
- `test_mutable_row_builder.py` tests the builder and its `changes()` output.
- `test_address_model.py` covers address keys, the address range of each memory type, nickname, comment and
  initial-value validation, the data type constants, the `AddressRow` class and the block tag helpers. The
  `AddressRow` tests cover the frozen dataclass, `replace` making a new row, the Initial Value and Retentive
  rules, and the derived properties.

## Service tests

The service tests need no Tk window. They still load tkinter, because importing `clicknick` runs
`src/clicknick/__init__.py`, which imports `app.py`. `test_blocktag.py` imports only pyclickplc.

- `test_block_service.py` covers block colors, the rename and delete of the matching tag, block name
  availability and duplicate block names, the `_D` tags of the T/TD and CT/CTD pairs, and renaming or removing
  a block tag.
- `test_row_service.py` tests fill down, clone structure and the edit session integration.
- `test_blocktag.py` tests pyclickplc's block tag functions: parsing edge cases, finding the paired tag, and
  block ranges.

## Backup tests

`test_backup_oracle.py` checks the backup rules in `src/clicknick/services/AGENTS.md`. It runs random edits,
builds, backups and restores, with injected copy, move, time-file and prune failures.

## Rung verify tests

`test_rung_verify_oracle.py` checks that `rung verify` never counts a rung that CLICK does not have. It makes
random programs with repeated rungs, pastes some of the differences and edits CLICK by hand. It then compares
the count with one made by counting copies. `test_live_rung_verify.py` covers the replies of `rung diff` and
`rung verify`.

## Rung drawing tests

- `ladder/test_drawing.py` tests the layout without Tk. It uses a fake font in which every character has the
  same width. Each instruction type in the box table has a test. So do marks, nicknames, comments and the
  column trim.
- `ladder/test_rung_canvas.py` paints drawings on a hidden Tk root. It also checks that 600 rungs lay out and
  paint in under 5 seconds.
- `ladder/drawing_samples.py` holds no tests. It builds rungs from CSV text for the two test files.
- `test_specimen.py` draws the rungs in `devtools/specimen/rungs/` with the text widths in `metrics.json`, and checks
  that each drawing matches its saved SVG. `devtools/specimen/README.md` says how to approve a change.

## User checks

The checks in `tests/user_checks` cover user actions that need no running copy of CLICK. A check
opens the real `ClickNickApp`, its windows and its sessions, and drives them with Tk calls and synthetic Tk
events. Your mouse and keyboard are left alone, but the windows show on your desktop while a check runs.
`make test` and CI leave the checks out. Run them yourself:

```bash
make user-checks UV_NO_SYNC=1                   # every check
make user-checks UV_NO_SYNC=1 CHECK=tag_browser # the checks whose names contain tag_browser
```

The run writes `dist/user-checks/notices.md`. That page lists every message box, file dialog, status line and
notice that each check saw, under the step that showed it, in run order. Sam reads it to judge the wording,
because a check cannot.

To add a check, write a test function in a `test_*.py` file in `tests/user_checks`. Nothing else is needed.
`conftest.py` gives the test the `usercheck` marker.

```python
def test_csv_save_reports_the_rows_edited(app, mock_project, notices) -> None:
    """CSV Save reports the number of rows edited."""
    notices.step("Load the nicknames with File > Load Nicknames from CSV")
    notices.answer("Select Nickname CSV", str(mock_project.nicknames))
    choose_menu(app.root, "File", "Load Nicknames from CSV...")
    ...
    assert editor.status_var.get() == "Saved 2 rows"
```

- The first line of the docstring is the check's title on the page. Describe the action and expected result from the issue.
- `app` is a `ClickNickApp` with its main window hidden. Its window detector finds no CLICK window, so a
  check never reaches a real one.
- `mock_project` is the conveyor project of `devtools/mock_project.py`, saved in the test's temp folder.
  `devtools/record_simulator_gif.py` uses the same project. To make a save in CLICK, call
  `mock_project.save()` with a new program, TagMap or Project.ini text. It writes the ladder CSVs, the
  nickname CSV and the pyrung workspace again, as a build does after a CLICK save. It also replaces the
  result of `mock_project.analysis`. Pass `MockProject` your own program to start from another project.
- `notices` records what the check sees. `notices.step()` starts a step. Every message box, file dialog and
  `simpledialog` goes through `notices`. A box that only shows a message returns OK. A box or dialog that asks
  takes the answer that you gave earlier with `notices.answer(match, value)`, where *match* is part of its
  title or text. A file dialog returns *value* as the chosen path. If no answer matches, the box returns as if
  the user cancelled, and the check fails when it ends. A dialog that ClickNick draws itself, such as the
  Rename or Export to CSV dialog, does not go through `notices`. Drive its widgets directly.
- The main window's status line is recorded. So are the texts of each window that `_watched()` in
  `conftest.py` lists, from the moment the window opens: the Address Editor's status line and the notice
  above its table. To record another window's text, add it to `_watched()`. For one check only, call
  `notices.watch(variable_or_widget, "where it shows")` or `notices.record("where it shows", text)`.
- `drive.py` acts as a user does: `choose_menu`, `type_into_cell`, `double_click_tree_item`, and `settle`
  and `wait_until`, which let Tk run.
- A check that starts a simulation must not clash with another simulation on this computer, because both
  would listen on Modbus port 502. Set a free port with `SimulationSession.set_modbus_port()` before
  `turn_on()`.
- A check of the Simulator uses `make_rig` from `tests/user_checks/sim_rig.py`. Import it into the test
  module as a fixture. It opens the real Simulator window for a mock project. The simulation runs pyrung and
  listens on a Modbus port of its own. `Rig.save()` is a save in CLICK. `Rig.wait()` and `Rig.settle()` let Tk
  run its main loop. The simulation's threads post their work to a `UiInbox`, and a Tk timer runs it. While
  Tk does not run, the simulation stays in STARTING.
- `make_rig(..., durable=True)` makes the mock project's pyrung workspace the PLC's durable workspace, as
  Workspace setup does. Record then saves in its `tests` folder. Without it, the rig runs on the temporary
  workspace, and Record opens Workspace setup instead. `Rig.workspace_setups` counts how many times that
  happened.
- A unit test's fake scheduler runs a `UiInbox` pump with its zero-delay jobs. `FakeScheduler.run_ready`
  in `tests/test_simulation_session.py` stops when a pump finds the inbox empty.
- `MockProject.save()` writes the workspace with the analysis build's own code, so the workspace has the
  same files as the app's, `csv/nicknames.csv` included.
- `MockProject.save()` takes `address_edits` to change the nickname or comment of an address after the
  TagMap wrote them.
- Record the result on the issue or its pull request. Close the issue only when all its checks pass.
