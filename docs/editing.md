# The tag list, fixed

CLICK gives you one flat table: every address, one nickname column, one comment column, edited a cell at a time or round-tripped through Excel. Everything on this page is about that table: adding to it, editing it, organizing it, and finding your way around it.

## Add

Fill a pattern down a selection: `Alm1` becomes `Alm2`, `Alm3`, and so on. Clone a structure: `Alm1_ID` and `Alm1_Val` become the matching `Alm2` pair. In any CLICK instruction dialog, type `Alm1.id` and autocomplete reaches `Alm1_id`.

## Edit

The Address Editor:

- opens different address sections in separate windows, takes pasted ranges of cells, and flags duplicate nicknames and invalid values as you type.
- searches with <kbd>Ctrl</kbd>+<kbd>F</kbd> and replaces with <kbd>Ctrl</kbd>+<kbd>R</kbd>, across nicknames and comments or within the current selection. Regular expressions work, including `^` and `$` anchors and capture groups such as `\1` in replacements.
- sets a comment's annotations in a dialog when you right-click the comment cell, so you do not type the bracket syntax: read-only, external, choices, min and max, unit of measure, physical timing. Check Program and the Console read them.
- undoes a whole bulk operation as one step, and lets you review every change before it syncs to CLICK.

![Address Editor demo](https://github.com/user-attachments/assets/ee7b1914-2f18-483a-ace1-84c2aa8eea98)

After a Sync, ClickNick makes CLICK redraw the renamed nicknames in its ladder. To turn the redraw off, and for what that changes, see [Where ClickNick writes](help/index.md#where-clicknick-writes).

## Organize

Give a range of addresses a name and a color. Blocks show up in the editor, in the Tag Browser, and as a unit you can drop into a Data View.

CLICK has no UDTs, but structured names don't have to look like one giant flat table. The Tag Browser turns the nickname list into an outline. Single underscores create levels, so `SupplyTank_Pump_Status` becomes:

```text
SupplyTank
└── Pump
    └── Status
```

Trailing numbers are read as arrays: `Alm1_id`, `Alm1_value`, `Alm2_id`, and `Alm2_value` group under `Alm[1-2]`. Double-click an item to edit it. The outline is built from names alone; nothing in the project changes, and a naming convention you already follow is all it takes.

![Tag Browser screenshot](https://github.com/user-attachments/assets/07928355-180e-4b00-b0bb-07ad2bdbe831)

## Navigate

Autocomplete in every instruction dialog is [tour stop 2](tour/autocomplete.md).

The Address Editor's filter box also understands what the program does with a tag:

- `input:` shows tags the ladder reads but never writes: your physical inputs and HMI bits.
- `output:` shows tags it writes but never reads: your physical outputs.
- `pivot:` shows the ones in between.
- `isolated:` shows nicknamed addresses that no rung touches.
- `upstream:MotorOut` shows everything that feeds a tag, however many rungs away. For a tag that a subroutine writes, `upstream:` stops at the rungs that call the subroutine.
- `downstream:StartPB` shows everything that a tag feeds.

`tree:Tank_Pump1` shows that nickname and the ones under it, such as `Tank_Pump1_Run`. Double-clicking the nickname in the Tag Browser sets the same filter. Prefixes combine with text, so `upstream:MotorOut ^Alm` narrows to the alarms that can hold a motor off.

To hand the tags that a filter shows to another tool, run `clicknick-cli tag export --file hmi.csv ^Hmi_ --flag public`. It writes the tags with a nickname that match the filter text to a nickname CSV, the same file as **File > Export to CSV**. `--flag` keeps only the tags with that flag (`readonly`, `external`, `final` or `public`) and may repeat. `--regex PATTERN` keeps the tags whose address, nickname or comment match the pattern. A relative `--file` starts in the folder where you run the command. The file holds your unsaved edits, and the reply says how many of the tags have them.

Data Views are built by name. Load the `.cdv` files from the open project into tabs, add addresses by nickname, and drag to reorder. Double-click a tag in the Tag Browser to add it to the Data View, or double-click a group to add the whole structure or block at once. After you save a Data View, close it in CLICK if it is open there, then save the project in CLICK. A new Data View is imported into CLICK by hand.

## Where these write

Address Editor and Data View changes live in CLICK's temporary files until you save in CLICK Programming Software. Review them before you do. [Where ClickNick writes.](help/index.md#where-clicknick-writes)

[Back to the tour](tour/autocomplete.md){ .md-button .md-button--primary } [Help](help/index.md){ .md-button }
