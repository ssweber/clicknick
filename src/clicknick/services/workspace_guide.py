"""ClickNick's guide files in the workspace, and its permission in ``.claude/settings.json``.

pyrung writes its guide files without a word about ClickNick. Each workspace build writes
``AGENTS.clicknick.md`` for an AI assistant and ``README.clicknick.md`` for the engineer
(``write_guides``). The build then adds ``CLICKNICK_CLI_PERMISSION`` to the
``.claude/settings.json`` that pyrung wrote. A build that fails before it replaces ``src/plc``,
or a request that fails before its build starts, writes ``BUILD_FAILED_FILE`` at the
workspace root (``build_failed_text``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

#: Where the workspace lives. A temporary workspace is in CLICK's temporary folder, which
#: CLICK deletes when it closes. A persistent one is a folder that the user picked.
WorkspaceKind = Literal["temporary", "persistent"]

#: The permission that lets Claude Code run ``clicknick-cli`` in the workspace without asking.
CLICKNICK_CLI_PERMISSION = "Bash(clicknick-cli *)"

#: The guide for an AI assistant, at the workspace root.
AGENTS_GUIDE = "AGENTS.clicknick.md"
#: The guide for the engineer, at the workspace root.
README_GUIDE = "README.clicknick.md"
#: Both guides. The build passes this to pyrung as ``host_guides``, and pyrung links each file.
GUIDE_FILES = (AGENTS_GUIDE, README_GUIDE)
#: The file that a failed build or build request writes at the workspace root while
#: ``src/plc`` is from an earlier build (``build_failed_text``). The next build that replaces
#: ``src/plc`` deletes it.
BUILD_FAILED_FILE = "BUILD_FAILED.clicknick.md"

_NOTICE = "ClickNick writes this file again on every build, so do not edit it."

_AGENTS_TITLE = f"""\
# ClickNick

This file tells you how to work with ClickNick. ClickNick built this folder from
the engineer's CLICK project. This folder is ClickNick's workspace for that
project.

{_NOTICE}

## First
"""

_FIRST_BUILD_FAILED = f"""\
- If this folder holds `{BUILD_FAILED_FILE}`, read it before anything else.
"""

_FIRST_TEMPORARY = """\
- When CLICK closes, it deletes this whole folder. To keep your work, copy the
  folder somewhere else first.
"""

_FIRST = """\
- Each time the engineer saves in CLICK, ClickNick builds this folder again.
  ClickNick also builds it when it connects to the CLICK project. If you edited
  `src/plc/` and CLICK's program and nicknames have not changed since the last
  build, the build keeps your edits. Otherwise the build replaces `src/plc/`,
  and your edits are in `backup/src/plc/`. `clicknick-cli restore` puts them
  back. Then `clicknick-cli rung diff` shows the rungs that they change. A Sync
  and a save after `tag apply` change the nicknames, so the build after that
  save replaces your edits.
- To run the program, ask the engineer to click **Simulate** in ClickNick.
- To change the program, edit `src/plc/`. Then propose the change with
  `clicknick-cli tag apply` and `clicknick-cli rung apply`. The engineer takes it
  into CLICK.

## Reach ClickNick

You reach ClickNick with `clicknick-cli`. It works only while ClickNick is open
and connected to the project. If a command says
`Found no running ClickNick. Start ClickNick and try again.`, ask the engineer to
open ClickNick and connect it. Then run the command again.

`clicknick-cli help` lists every command. ClickNick's help is at
https://pyrung.com/clicknick/help/.

`clicknick-cli hardware` names the PLC, its CPU, and the module in each option
slot and expansion position, with the addresses of their inputs and outputs. Run
it before you reason about which inputs and outputs exist.

## This folder
"""

_TEMPORARY = """\
This folder is inside CLICK's temporary folder. When CLICK closes, it deletes the
whole folder, with your tests, the backups and `.venv/`. To keep your work, copy
the whole folder somewhere else before CLICK closes.

You can run `uv run pytest` in a copy without ClickNick. But every
`clicknick-cli` command works on the workspace, whatever folder your terminal is
in. Before `tag apply` or `rung apply`, copy your edits back into the workspace.
"""

_PERSISTENT = """\
This folder is outside CLICK's temporary folder. When CLICK closes, the folder
stays, with your tests and the backups. Every `clicknick-cli` command works on
the workspace, whatever folder your terminal is in.

The folder above this one may hold the workspaces of several PLCs. Run `uv` and
`pytest` in this folder, not in the one above it.
"""

_REST = f"""\
Each build replaces `csv/`, `nicknames.csv`, `run.py`, `project_to_csv.py`, the
two `*.pyrung.md` files and the two `*.clicknick.md` files. It also replaces
`src/plc/` and `nicknames.pyrung.csv` and deletes `csv_output/`, unless it keeps
your edits in `src/plc/`. Before it replaces your edits, it backs them up. See
"Backups" at the end of this file. The build keeps your other files, such as
`backup/`, `tests/`, `pyproject.toml`, `uv.lock` and `.venv/`.

In `pyproject.toml`, the build sets the pyrung entry to the pyrung that
ClickNick runs, so do not change it. The next `uv sync` installs that pyrung.

If the engineer has never saved the CLICK project, ask them to save it before
you edit `src/plc/`.

`csv/` holds the ladder from CLICK's last save. `nicknames.csv` holds the
nicknames that ClickNick read from the CLICK project for the last build. pyrung
built `src/plc/tags.py` from it. Read both, but do not edit them. To change a
tag, edit `src/plc/tags.py`. `nicknames.pyrung.csv` holds pyrung's export of
`src/plc/tags.py` as pyrung generated it. `project_to_csv.py` and `tag apply`
compare your code with it, so do not edit it. ClickNick writes
`src/plc/nicknames.pyrung.csv.sha256` to name the export that belongs with
`src/plc/`. `tag apply` refuses `src/plc/tags.py` beside any other export, so
do not edit, move or delete the stamp. Do not edit `run.py` either. The next
build replaces it.

## Simulation

Before you run `uv run pyrung live`, ask the engineer to click **Simulate** in
ClickNick. Simulate starts a session on `run.py`, and ClickNick's Simulator and
its Console show that session. Clicking Simulate is also how the engineer agrees
to the session.

The simulation keeps running after the Simulator window closes. **Stop** beside
the Test heading in ClickNick's main window ends it. `clicknick-cli` still works
after that.

To see the machine's real state, ask the engineer for a PLC data file. In CLICK
they choose **PLC > Read Data from PLC > All > Save**. In ClickNick's Simulator
they choose **PLC Data... > Browse...** and pick the file. A file already saved
in `tests/data/` is listed in the **PLC Data...** menu, and they can choose it
there. The simulation starts over from the file, and again each time the file
changes. Do not load the file in `run.py`. The next build replaces `run.py`.

When the engineer saves a PLC data file in ClickNick, ClickNick copies it to
`tests/data/`, named for its date, kind and name, such as
`2026-12-09-bug-infeed-stuck-after-jam-reset.csv`. The kind is `bug`,
`startup` or `recipe`. A `.md` with the same name beside it says what the state
is and what the engineer wants. Read it before you use the state.

A tag's comment can say how an input answers one of the machine's outputs. The
Simulator reads it there. For example:

    clicknick-cli tag set-physical Clamp_FB Clamp --on-delay 50ms --off-delay 200ms
    clicknick-cli tag set-link Clamp_FB Clamp_Out

The first line says that the input `Clamp_FB` comes from a device named `Clamp`,
and how long the device takes to answer. The second says that the output
`Clamp_Out` drives it. `clicknick-cli help` lists the other options of
`tag set-physical`.

## Where the program stops

A marker in `src/plc/` stands in for a rung of CLICK's program:

- `undecoded(...)` stands where ClickNick could not read the rung.
- `as_drawn(...)` stands where CLICK's Syntax Check refuses the rung, such as a
  rung with a bridge or a missing wire. It holds the rung's rows as CLICK drew
  them. The `comment(...)` above it says why CLICK refuses the rung.

The scan stops at a marker. In the main program the marker acts as an end, and
in a subroutine as a return. Nothing after it in the same program runs in the
simulation. `clicknick-cli check` lists each marker in a `NOTE:` line. Inside a
For loop, and for a `next()`, the build writes an empty rung instead of a
marker, and the Simulator refuses to run the program. A rung inside a For loop
that CLICK's Syntax Check refuses fails the build.

Tell the engineer which rung it is, and pass on what the `NOTE:` line says.
Never move a marker, and never delete one. A paste from Review Changes would
then delete CLICK's rung. If the engineer asks, replace the marker with the
rung's logic. The paste then replaces CLICK's rung with that logic.

For an `as_drawn(...)` rung, the fix is to redraw the rung in CLICK until its
Syntax Check passes, and to save. ClickNick then builds the workspace again.
Until then, `rung apply` writes the rung back as CLICK drew it, so Review
Changes never offers an unchanged `as_drawn(...)` rung as a change.

If a build fails before it replaces `src/plc/` and `csv/`, ClickNick writes
`{BUILD_FAILED_FILE}` in this folder. The file holds the error that ClickNick's
Workspace group shows. While the file is there, `src/plc/` and `csv/` are from
an earlier build, and may not match CLICK's project. Do not edit `src/plc/`, and
do not run `tag apply` or `rung apply`. Tell the engineer the error. ClickNick
deletes the file when a build replaces `src/plc/` and `csv/`.

## Propose changes

First run `clicknick-cli rung list`, to check that ClickNick sees this project.
It lists the programs. `rung list main` lists the main program's rungs and their
comments. For a free address, run `clicknick-cli unused C` (the next free C),
`unused DS 3` (3 free DS in a row) or `unused C1031 C1414` (a free bit near each).

For tags, edit `src/plc/tags.py` and run `clicknick-cli tag apply`. It stages
only the rows that changed, as unsaved edits, and opens the Address Editor on its
Changed filter. For a single change, a `tag set-*` command does the same without
the file, such as `clicknick-cli "tag set-choices ExampleState IDLE:0 FILLING:1"`.
The engineer then clicks Sync in the Address Editor. `rung apply` stages the
edits in `tags.py` too. Review Changes then starts on its Tags row, where the
engineer checks the tags and clicks Sync before pasting the rungs. `rung diff`
ends with a `NOTE:` line while `tags.py` holds edits that are not staged.

For rungs, edit `src/plc/` and then:

1. Run `clicknick-cli check`. It checks the program with the rules of
   **Tools > Check Program**. It first prints any warning from the last build,
   with `NOTE:` at the start of each line. It does not replace `rung apply`,
   which also refuses what CLICK cannot take. `clicknick-cli check --list`
   lists every check with its title and marks the ones that run. The engineer
   chooses them in **Tools > Check Program > Choose Checks**.
2. Run `clicknick-cli rung diff`. It shows the rungs that your edits change, and
   why each one differs. It opens no window and stages nothing.
3. Run `clicknick-cli rung apply`. It runs this folder's `project_to_csv.py` to
   export `src/plc/` to `csv_output/`, so you do not run that script yourself.
   Then it opens Review Changes. `rung apply main` stages one program, and
   `rung apply main --select r3` one rung. Run it again to refresh or reopen the
   window.
4. The engineer follows each step in Review Changes: usually Copy, paste in
   CLICK, then Next. A difference that replaces several rungs is one step. The
   engineer selects all of them and pastes over them, with no delete.
5. The engineer saves in CLICK, and ClickNick builds this folder again.
6. Run `clicknick-cli rung verify`, as the next section says.

While edits wait for the engineer, each `tag` and `rung` command ends with a line
in square brackets, such as:

    [1 tag synced | 3 rungs staged | Next: Paste rungs if needed, then Save in CLICK]

The line counts the edits that wait, and names the engineer's next step. A tag
counts as `staged` until the engineer clicks Sync. Then it counts as `synced`
until the engineer saves in CLICK. A rung counts as `staged` until CLICK's last
save holds it. A copy to the clipboard does not count as a paste.

A save in CLICK drops every edit that the engineer has not taken in yet: rungs
not pasted and tags not synced. Before the engineer saves, tell them which edits
still wait. When a change touches tags and rungs, ask the engineer which order
they want:

- Together: apply the tags and the rungs, then save once.
- Tags first: apply the tags, Sync and save before you write any rung code.

If a save builds this folder again after `rung apply` but before the engineer
pastes, and `src/plc/` no longer holds your edits, do this:

1. Run `clicknick-cli restore`.
2. Run `clicknick-cli rung diff`, and read the list. A rung that you did not edit
   may be the engineer's own change. Do not overwrite it. Put CLICK's version of
   that rung in `src/plc/` first.
3. Run `rung apply` again.

## After the save

Run `clicknick-cli rung verify`, not `rung diff`. It says how many of the staged
rungs CLICK has, and lists the missing ones. It exits with code 1 if a rung is
missing, if CLICK has extra rungs in a program that you exported, or if it cannot
tell. It checks all your edits, even after `--select`. Its list includes rungs
that the engineer skipped. Ask the engineer before you propose a skipped rung
again.

- If it says `CLICK just saved. Try again in a few seconds.`, wait and run it
  again.
- If it says that ClickNick cannot read CLICK's saved files, ask the engineer to
  save in CLICK, then run it again.
- If CLICK has extra rungs, ask the engineer. They may be the engineer's own
  change, or a delete step that was not done.
- If rungs are missing that the engineer did not skip, run
  `clicknick-cli restore`. If a later save also held edits, use `restore list`
  and `restore <time>`. Then follow the steps above from `rung diff`.

The count can be too low, for example if the engineer edited another rung of the
same program. `rung verify` does not check that a whole subroutine was deleted.
ClickNick forgets the staged rungs when it closes or connects to another project.

## Backups

Before a build replaces `src/plc/` that holds edits, ClickNick copies it to
`backup/src/plc/`. The backup that was there moves to
`backup/older/<time>/src/plc/`. Each backup keeps the `nicknames.pyrung.csv`
of its code beside its `src/plc/`. ClickNick keeps 5 backups.
`clicknick-cli backup` makes one by hand. `rung apply` does not touch the
backups.

`clicknick-cli restore` puts back the newest backup. `restore list` lists the
older ones, and `restore <time>` puts one back. Before a restore replaces
`src/plc/`, it backs up any edits there that no backup holds. It puts back the
backup's `nicknames.pyrung.csv` too. A backup that ClickNick 0.30.0 made has
none, so `tag apply` refuses its tags. Edit and apply from `src/plc/`, never
from `backup/`.

## A C-more panel

Ask the engineer whether a C-more panel goes with this PLC. The panel's project
can tell you more about the program: its tags, its messages and its alarm
events. pycmore, a command that reads a C-more project, reads them while the
engineer has the project open in C-more Programming Software. pycmore's
documentation, at https://pyrung.com/pycmore/, says how to install it and which
C-more versions it supports. `pycmore status` names the C-more version that is
open and its project. Ask the engineer before you run `pycmore push`, which
changes the panel's project.
"""


_README_TITLE = f"""\
# ClickNick

ClickNick builds this folder from your CLICK project.
{_NOTICE}
"""

_README_TEMPORARY = """\
- When CLICK closes, it deletes this folder. Copy it first to keep your tests.
- Each time you save in CLICK, ClickNick builds this folder again.
"""

_README_PERSISTENT = """\
- This folder stays when CLICK closes.
- Each time you save in CLICK, ClickNick builds this folder again.
"""

_README_REST = """\
- To run the program, click **Simulate** in ClickNick.
- Changes go into CLICK through [Review Changes](https://pyrung.com/clicknick/help/#review-changes).
- Save in CLICK last. A save drops every change that you have not pasted or synced.
"""


def agents_guide(kind: WorkspaceKind) -> str:
    """Return ``AGENTS.clicknick.md`` for a workspace of *kind*, as Markdown."""
    if kind == "temporary":
        first = f"{_FIRST_BUILD_FAILED}{_FIRST_TEMPORARY}{_FIRST}"
        return f"{_AGENTS_TITLE}\n{first}\n{_TEMPORARY}\n{_REST}"
    return f"{_AGENTS_TITLE}\n{_FIRST_BUILD_FAILED}{_FIRST}\n{_PERSISTENT}\n{_REST}"


def readme_guide(kind: WorkspaceKind) -> str:
    """Return ``README.clicknick.md`` for a workspace of *kind*, as Markdown."""
    where = _README_TEMPORARY if kind == "temporary" else _README_PERSISTENT
    return f"{_README_TITLE}\n{where}{_README_REST}"


def build_failed_text(error: str) -> str:
    """Return ``BUILD_FAILED_FILE`` for a build that failed with *error*, as Markdown.

    *error* is the text that the Workspace group shows. It can span lines.
    """
    quoted = "\n".join(f"    {line}".rstrip() for line in error.splitlines() or [""])
    return f"""\
# The last build failed

ClickNick could not build this folder from CLICK's project. The error was:

{quoted}

`src/plc/` and `csv/` are from an earlier build, and may not match CLICK's
project. Do not edit `src/plc/`, and do not run `clicknick-cli tag apply` or
`rung apply`. Tell the engineer the error above.

ClickNick deletes this file when a build replaces `src/plc/` and `csv/`.
"""


def write_guides(folder: Path, kind: WorkspaceKind) -> None:
    """Write each file in ``GUIDE_FILES`` for a workspace of *kind* into *folder*."""
    texts = {AGENTS_GUIDE: agents_guide(kind), README_GUIDE: readme_guide(kind)}
    for name in GUIDE_FILES:
        (folder / name).write_text(texts[name], encoding="utf-8")


def allow_clicknick_cli(settings: Path) -> None:
    """Add ``CLICKNICK_CLI_PERMISSION`` to the allow list in *settings*.

    *settings* is the ``.claude/settings.json`` that pyrung has just written. If the file is
    missing, create it with the one permission. Raise ``ValueError`` if the file is not a JSON
    object with an optional ``permissions.allow`` list.
    """
    data = json.loads(settings.read_text(encoding="utf-8")) if settings.is_file() else {}
    if not isinstance(data, dict):
        raise ValueError(f"{settings} does not hold a JSON object.")
    permissions = data.setdefault("permissions", {})
    allow = permissions.setdefault("allow", []) if isinstance(permissions, dict) else None
    if not isinstance(allow, list):
        raise ValueError(f"{settings} has no permissions.allow list.")
    if CLICKNICK_CLI_PERMISSION not in allow:
        allow.append(CLICKNICK_CLI_PERMISSION)
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
