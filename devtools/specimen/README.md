# Rung specimen

This folder holds a set of rungs and a picture of each one. The pictures show how ClickNick draws each
instruction and a range of branches. After you change the drawing code, redraw the pictures and compare
them with the committed ones. Then you can see which drawings changed.

```bash
make specimen UV_NO_SYNC=1
```

The command redraws every picture in `pictures/`. Then it writes `dist/specimen/compare.html`. The page
shows only the pictures that differ from HEAD. To compare with another commit, pass
`SPECIMEN_ARGS="--ref main"`.

`tests/test_specimen.py` draws every rung and fails when a drawing differs from its picture in
`pictures/`. It takes a few seconds, and it runs in `make test` and on CI. When it fails, run
`make specimen` and look at the compare page. If the new drawings are right, commit the pictures that
it changed with your code. That commit is the approval. GitHub then shows each changed picture before
and after in the pull request.

## The compare page

The page starts with how many pictures changed, how many are new, how many are the same and how many are
gone. For each changed picture, it shows three views side by side:

- the committed picture;
- the new picture;
- both together, the committed one in red and the new one in green, each at half opacity.

Under the views, the page lists the lines of the SVG that changed.

## The page of all pictures

`make specimen` also writes `dist/specimen/all.html`. It shows every picture, sorted by name, with the
picture's name above it. A picture's 210 px copy sits right under it. The page links to
the files in `pictures/`, so it always shows what is in the folder now.

## What is in the folder

- `rungs/` holds one CSV for each rung, in laddercodec's CSV format. The file's name is the picture's
  name. `timer-on-delay.csv` draws as `pictures/timer-on-delay.svg`.
- `specimen.toml` holds the invented nicknames that the pictures show. It also lists the extra pictures
  that draw a rung another way, for example with the changed cells marked, or with no nicknames.
- `pictures/` holds the SVGs. `<name>.svg` is the rung at full width. A rung that has an instruction box
  is also drawn with the box limit that Review Changes uses in its smallest window (210 px). The limit
  makes a wide box stack its fields and wrap its text. If that changes the drawing, the script writes
  it as `<name>.box210.svg`. If the drawing stays the same, there is no `.box210` file.
- `metrics.json` holds the width of each character in each font, and each font's line height.
- `specimen.py` is the script that the Make targets run.

## Why every machine draws the same pictures

The script lays out each rung with `lay_out_rung`, the code that the app uses. The layout needs the width
of every text. In the app, Tk measures it with the fonts on that machine. Here the script adds up the
widths of the characters in `metrics.json`. So the layout does not depend on the machine's fonts or
screen scale. The script writes each number rounded to 0.5 px, and writes each element on a line of its
own in a fixed order. The same code gives the same bytes on every machine.

`metrics.json` was measured with Tk on Windows at 100% scale, in Segoe UI. For each text in the specimen,
the sum of its characters' widths equals Tk's width of the whole text. The measure command prints the
largest difference, and it was 0 px.

A browser draws an SVG's text with the fonts of the machine that shows it. Without Segoe UI, the text
shows in another sans-serif font, and it may not fit the space that the layout left for it. The SVG
itself is still the same file.

## When to measure again

```bash
make specimen-measure UV_NO_SYNC=1
```

Run it only when the fonts or the app's font sizes change (`FAMILY` or `FONT_SPECS` in
`widgets/rung_canvas.py`). It measures each printable ASCII character and "…" with the real Segoe UI. It
also measures any other character in a text that the specimen draws, such as a comment or a nickname. Run
it on Windows at 100% scale. Then run `make specimen` and commit `metrics.json` with the pictures. Most
pictures will change.

If you add a rung with a character that `metrics.json` lacks, `make specimen` stops and tells you to
measure again.

## What the pictures do not check

The pictures come from the shapes that `lay_out_rung` returns. They do not go through
`rung_canvas.paint`, which turns the shapes into Tk Canvas items in the app.
The layout places some shapes to suit Tk's pixels. For example, a contact's right bar sits 1 px
further out. In the SVG, a contact's middle then sits half a pixel left of centre.
`tests/ladder/test_rung_canvas.py` covers `paint`.

## Add a rung

1. Write the rung as a CSV of one rung in `rungs/`. Name it after what it shows, such as
   `branch-after-compare.csv`. Use invented names only.
2. Paste it into a CLICK that the runner starts:
   `devtools/click_runner.py paste CSV --out DIR --add-end`. DIR must be a new or empty folder. Add the
   rung only if Syntax Check reports no errors and the saved rung matches the CSV (`rungs.same` in
   `DIR/result.json`). Copy the rung as CLICK saved it, from `DIR/csv/main.csv`.
3. The rung uses the nickname set `plain`. To use another set, add a line for it under `[rungs]` in
   `specimen.toml`.
4. Run `make specimen` and commit the CSV and its new pictures.

A new rung adds pictures and does not rename the others. Each picture has the name of its rung.
