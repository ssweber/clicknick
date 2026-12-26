# Ladder Module Agent Workflow

## Scope

The encoder/decoder core lives in the standalone [`laddercodec`](https://github.com/ssweber/laddercodec) package. This directory (`ladder/`) contains **clipboard I/O, program service functions, and the CLI**:

- **program.py** — Service functions (encode, decode, MDB provisioning, program save/load). Pure logic, no print/input/sys.exit. Used by both CLI and GUI.
- **cli.py** — `clicknick-rung` CLI. Thin wrapper: argparse, interactive prompts, presentation. Calls program.py services.
- **clipboard.py** — Win32 clipboard interaction (copy/read/clear, Click format 522)
- **codec_warnings.py** — Records every warning that laddercodec issues and gives each one a rule. Run every
  laddercodec call that reads CLICK's bytes or writes a CSV inside `recording()`, and pass what it records to
  `sort_warnings`. A laddercodec warning with no rule counts as a rung that ClickNick cannot read. When
  laddercodec adds a warning class, add its rule there. Keep each block to one laddercodec call. Only one
  `recording()` block runs at a time, so the Tk thread can wait for one call by the build worker. A call
  whose result ClickNick only shows, such as `csv_rows` in `_rung_summary` (`services/rung_diff.py`),
  records too and passes everything on (`pass_on`). Never call `sort_warnings`, `pass_on` or
  `pass_on_legacy` inside a `recording()` block. On the same thread, the block would record a laddercodec
  warning passed on there a second time.

`program_save` leaves out each rung comment that laddercodec cannot read (`Rule.COMMENT`). The rung keeps its
logic. The save records each such comment, by program and CLICK rung number, in `unread_comments.json` beside
the CSVs (`UnreadComment`). A save that leaves out none removes the file. Review Changes reads the record to ask
before a paste loses the comment. If laddercodec names no rung of the program, the record has no rung number,
and the save also writes a finding for the whole program to `legacy_encodings.json`.

`program_save_stripped` writes the bundle for Help > Export Stripped Project
(`services/stripped_export.py`). It writes neither JSON record, because the records can hold project text.
`write_bundle(strip="mark")` drops the comments, renames the subroutines, replaces the text in instructions and gives
each marker a fixed reason. If `write_bundle` raises, the export stops. `write_bundle` replaces each rung that it
cannot strip with a marker, and the export goes on. pyrung refuses a marker inside a For loop. So a trial write of each
program finds these rungs first, and `_replace_unreadable` puts an empty rung in place of each one that is inside a
loop or that holds a decoded `Next`. A `Next` held as raw bytes outside a loop gets a marker.

Some rungs become markers before `write_bundle` sees them, and that is intended. A rung that holds something unreadable
counts as undecoded, even if it also holds a raw instruction. A decoded rung that the CSV cannot hold becomes a marker
too. The user always learns which rungs are missing, why, and what else may be. The `UndecodedRungWarning` for a rung
that cannot be stripped can hold a real subroutine name. Show it only to the user. The export runs inside `silenced()`,
so no warning reaches stderr.

For encoder/codec work, **work in the laddercodec repo** (`../laddercodec`).

## Drawing rungs

```python
fonts = FontSet(root)                                   # widgets/rung_canvas.py
drawing = lay_out_rung(rung, fonts.metrics(), nicknames=names, marks=CellMarks("new", cells, rows))
paint(canvas, drawing, fonts, x, y)
```

The drawing has three parts:

- **drawing.py** lays out one laddercodec `Rung` as CLICK's Print Preview draws it. It returns a `RungDrawing`:
  a list of shapes (`Line`, `Rect`, `Oval`, `Arc`, `Poly`, `Text`) and its size in pixels. A shape names a
  font role and a colour role, not a Tk font or a colour. The module never imports tkinter. It measures text
  through the `measure` function in `Metrics`, so the tests pass a fixed-width fake.
- **boxes.py** is the table of boxes. It holds one `BoxSpec` for each laddercodec instruction type. A
  `BoxSpec` has six parts: the title, the corner text at the top right, the field lines, the input labels on
  the left, the outputs on the right, and an icon by the first output. `box_spec(token)` returns a box with the
  type's name for a type that has no row. Every token draws something.
- **widgets/rung_canvas.py** is the Tk side. `FontSet` makes one Tk font for each role and measures text.
  `paint` makes a Canvas item for each shape. `COLORS` maps each colour role to a colour. Windows draws some
  shapes off by a pixel, so `paint` adjusts three of them:
  - A line across or down runs from its lower end to one pixel past its higher end (`line_ends`),
    whichever way the layout drew it. Windows leaves out the last pixel that a line reaches. Without
    this, corners would have a gap, and a contact's bars would stop one pixel short at the bottom. A
    slanted line goes on one more pixel past its end, in its own direction.
  - A 1 px arc, such as each half of a coil's ( ), is drawn as runs of pixels (`arc_pixels`). The two
    halves are then mirror images.
  - A triangle gets an outline in its fill colour. An arrowhead that points down then sits on its shaft
    as one that points up does.

The layout follows these rules:

- The instruction starts in the column after the last column that holds anything but a wire or a blank. A
  `T` or a `|` counts as used.
- A wide rung draws on one line. CLICK's Print Preview wraps it. The pane that shows the drawing scrolls
  sideways instead.
- By default, each condition column is `metrics.cell` wide. A caller can pass `columns`, a table of widths
  from `column_widths`. Then each column is as wide as the widest thing that any of the measured rungs puts
  in it: a nickname line, an address with its badge, or a compare contact. A column with only wires is
  `2 * metrics.line` pixels wide. Every rung laid out with the same table draws every column of it. The
  columns and the outputs then line up from rung to rung.
- `RungDrawing.output_x` is where the output column (AF) starts. `RungDrawing.outputs` holds the shapes of
  the instructions, which are in `shapes` too. Review Changes draws them in a pane of their own that does not
  scroll sideways.
- `box_max` limits how wide an instruction is, from the start of the output column to the drawing's right
  edge. Review Changes passes 40% of a pane's width, but never less than 210 px. When a box would be wider,
  it changes the way CLICK does:
  - A field with several values puts each value on a line of its own, under the field's name.
  - A name and its text, such as Timer's `Unit  ms`, go on two lines.
  - A Math formula wraps after an operator, MOD included. It never wraps between a sign and its number, as in
    `DS1 * ( -5 )`.
  - The Drum's output list takes fewer columns.
  - The Drum's step grid keeps the squares that fit and ends each row with "…".
  - The nickname on an output, such as a Timer's done bit, wraps at a quarter of the limit (52 px at 210 px).
    This leaves the box room for its fields. A long nickname takes two lines and ends in "…".
  - A name, a nickname or a title that still does not fit ends in "…". Its `Text` keeps the whole text in
    `full`. The tooltip of a rung in Review Changes shows its pyrung code, which has the whole comment, the
    whole formula and every address. Under the code, it lists each `full` (`_in_full` in
    `views/rung_panes.py`).

  Without `box_max`, a box is as wide as CLICK draws it.
- At the smallest Review Changes window, 760x480, each pane is 361 px wide and the limit is 210 px. Without
  a limit, these are the widths of the instructions in the output column, in Segoe UI 9:

  | Instruction | Width (px) |
  |---|---|
  | A coil | 72 |
  | For | 162 |
  | Copy, Fill, Pack, Unpack, a raw box | 207 |
  | Shift | 220 |
  | Timer, Counter | 280 to 286 |
  | Search, Send, Receive | 294 to 319 |
  | Out with a mode, Math | 326 to 333 |
  | Drum | 389 |
  | Math with a 12-term formula | 526 |

  With the limit, each of these is at most 210 px wide, and the condition columns keep about 80 px of the
  pane.
- Each address gets a type badge before it: B, I, D, F, H or T. The bank's data type in pyclickplc picks the
  letter. A number gets the badge of the address beside it. In `DF1 >= 1.5`, both sides show F.
- A nickname from *nicknames* draws in blue above its address. A nickname that is too wide ends in "…", and
  its `Text` keeps the full name in `full`.
- *marks* names the condition cells and the instruction rows that changed. Each one gets one or more filled
  rectangles in the mark colour of its side behind it (`mark_cell` for a condition cell):
  - A changed contact fills its whole cell: the column's width and the row's height. The marks of
    neighbouring cells then line up.
  - A changed wire gets a band along it, `WIRE_MARK_PAD` pixels on each side. An added branch then shows as
    an added wire. A contact's wire down to the next row gets a band too. A 1 px wire covers the pixels
    from its position to its position + 1. The band reaches `WIRE_MARK_PAD` pixels past each side of it.
  - Where a band runs down beside a changed contact, the contact's mark widens to the band's outer edge
    (`square_marks`). The edge of the two marks is then one straight line.
  - An instruction row and the comment get a rectangle around what they draw (`mark`).
  - A changed value in a box gets a rectangle around the value and its nickname (`CellMarks.values`,
    `mark_values`). The rest of the box has no mark. The rectangle's edges are whole pixels. Two
    values on the same line of a box get marks with the same top and bottom. The box table names
    the field of the instruction that each value shows: `Field.keys`, `Info.key`, `Bit.key`,
    `Word.key` and `BoxSpec.corner_key`. `shown_keys` in `boxes.py` lists them. If a changed field
    has no value in the box, or the instruction is not a box (`is_box`), the whole instruction
    is marked instead.
  The pale background of the whole rung is the pane's job.
- *live* (`RungLive`) says what one scan did, for the Simulator's Why popup. Each contact in `cells` and each
  instruction in `rows` gets a colour behind it: `live.on` if it passed power and `live.off` if it did not. A
  compare contact and a box show a word's value after its address, as `DS1 = 5` (`with_value`). A cell, a row
  or a value that *live* leaves out draws as usual. Pass the same *live* to `column_widths`, so that the
  columns have room for the values.
- Send and Receive show the Modbus function code from laddercodec's `shown_function_code`. That is the code
  that the rung sets, or the default code that CLICK shows when the rung sets none. ClickNick does not work
  out the default itself. If laddercodec cannot work it out, the box shows no code line.

To add an instruction type, add a row to `BOXES`, and add a rung of it to `BOX_RUNGS` in
`tests/ladder/drawing_samples.py`. `test_every_box_table_row_has_a_test` fails until you do.

`tests/test_specimen.py` fails when a drawing no longer matches its saved picture. After you change the
layout, the table of boxes or the colours, run `make specimen UV_NO_SYNC=1`. It redraws
the rungs in `devtools/specimen/rungs/` as the SVGs in `devtools/specimen/pictures/`. Then it writes
`dist/specimen/compare.html`. The page shows each picture that differs from HEAD. Look at it, and commit the
changed pictures with your code. To add an instruction type, also add a rung of it to `devtools/specimen/rungs/`.
`devtools/specimen/README.md` says how.

The pictures use the text widths in `devtools/specimen/metrics.json`, not Tk's. The table was measured with Tk
on Windows at 100% scale, in Segoe UI. So every machine writes the same SVGs. Measure again
(`make specimen-measure`) only when `FAMILY` or `FONT_SPECS` in `widgets/rung_canvas.py` changes. The pictures do
not go through `paint`. `tests/ladder/test_rung_canvas.py` covers `paint`.

## Dependency

`laddercodec` is pinned exactly in `pyproject.toml` and `uv.lock` for releases. Updating the sibling checkout does not update ClickNick's installed codec. After publishing a new laddercodec release, update the pin and lockfile together, sync the environment, and run the ClickNick checks before releasing.

For temporary local codec development, you can use an editable install with `UV_NO_SYNC=1`. Keep the release metadata pinned to the published package.

## CLI usage

```bash
clicknick-rung guided FOLDER                # Interactive batch verify CSVs
clicknick-rung guided FOLDER --list         # List CSVs with descriptions
clicknick-rung guided FOLDER --restart      # Clear progress, start fresh
clicknick-rung program load FOLDER          # Load CSV bundle into Click (guided paste)
clicknick-rung program save FOLDER          # Decode Scr*.tmp → main.csv + subroutines/
clicknick-rung load FILE                    # Encode .csv/.bin → clipboard
clicknick-rung save FILE                    # Clipboard → .bin/.csv/both
clicknick-rung --mdb-path SC_.mdb ...       # Explicit MDB path (any subcommand)
```

### Interactive prompt (guided)

For each CSV: shows description, CSV shape, copies to clipboard, then prompts:

- **[w]orked** — paste worked; copy rung back for comparison/saving
- **[c]rashed** — Click crashed; optionally record details in progress log
- **[n]ot as expected** — pasted but looks wrong; record description in progress log, optionally save `.bin`
- **[s]kip** — skip this fixture
- **[q]uit** — stop

Progress is tracked in `verify_progress.log` in the folder. Re-running resumes automatically; `--restart` clears it.

### MDB integration

The CLI detects the running Click project's SC_.mdb by itself. Before it pastes, it makes sure the operand addresses exist. Contacts and coils require this.

If `--mdb-path` names no file, `load`, `guided` and `program load` stop with an error before they copy anything. `save` and `program save` do not read the option. If adding the addresses to that SC_.mdb fails, `load` stops with an error and copies nothing. `guided` and `program load` print the error on stderr and offer to try again. If you skip or quit there, the CSV is recorded as an error, and the run exits 1. Without `--mdb-path`, the CLI prints a warning on stderr when the CLICK window has no SC_.mdb or adding the addresses fails, and copies the rungs anyway.

## Shell hygiene

Never inline multi-line content in bash commands (echo, printf, python -c, cat <<EOF).
Use the Write/Edit tool to create .py scripts, then run them with `uv run`.
