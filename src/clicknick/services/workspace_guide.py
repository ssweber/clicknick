"""ClickNick's part of the workspace guide, and its permission in ``.claude/settings.json``.

pyrung writes the guide files without a word about ClickNick. The workspace build passes
``workspace_guide()`` to pyrung as ``additional_guide``, and pyrung puts it at the end of
``AGENTS.pyrung.md``. The build then adds ``CLICKNICK_CLI_PERMISSION`` to the
``.claude/settings.json`` that pyrung wrote.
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

_INTRO = """\
## ClickNick

ClickNick built this folder from a CLICK project. It builds the folder again after
every save in CLICK. You reach ClickNick with `clicknick-cli`, which works only
while ClickNick is open and connected to that project. If a command says
`Found no running ClickNick. Start ClickNick and try again.`, ask the engineer to
check that ClickNick is open and connected, then run the command again.

`clicknick-cli help` lists every command. ClickNick's help is at
https://pyrung.com/clicknick/help/.

### This folder
"""

_TEMPORARY = """\
This folder is in CLICK's temporary folder. When CLICK closes, it deletes the
whole folder, with your tests, the backups and `.venv/`. To keep them, copy the
whole folder somewhere else before CLICK closes.

A copy of this folder works offline: `uv run pytest`, `run.py`, the VS Code
debugger and `project_to_csv.py`. But every `clicknick-cli` command works on
ClickNick's active folder, whatever folder your terminal is in. Before
`tag apply` or `rung apply`, copy your edits back into the active folder. Or
export the copy, and ask the engineer to load its `csv_output/` with
**Ladder > Compare with > Folder...** in ClickNick.
"""

_PERSISTENT = """\
ClickNick keeps this folder outside CLICK's temporary folder. When CLICK closes,
the folder stays, with your tests and the backups. Every `clicknick-cli` command
works on the workspace that ClickNick set up for the open project, whatever
folder your terminal is in.
"""

_REST = """\
A build replaces `src/plc/`, `csv/`, `nicknames.csv`, `run.py`,
`project_to_csv.py` and the two `*.pyrung.md` files, and it deletes
`csv_output/`. It keeps your other files, such as `backup/`, `tests/`,
`pyproject.toml`, `uv.lock` and `.venv/`. A restart of ClickNick does not
replace `src/plc/`.

`csv/` holds the ladder in CLICK's last save. Read it, but do not edit it. If the
engineer has never saved the CLICK project, ask them to save it before you edit
`src/plc/`.

### Backups

Before a build replaces `src/plc/` that holds edits, ClickNick copies it to
`backup/src/plc/`. The backup that was there moves to
`backup/older/<time>/src/plc/`. ClickNick keeps 5 backups. `clicknick-cli backup`
makes one by hand. `rung apply` does not touch the backups.

`clicknick-cli restore` puts back the newest backup. `restore list` lists the
older ones, and `restore <time>` puts one back. Before a restore replaces
`src/plc/`, it backs up any edits there that no backup holds. Edit and apply
from `src/plc/`, never from `backup/`.

### Simulation

Before you run `uv run pyrung live`, ask the engineer to click **Simulate** in
ClickNick. That starts the session, and it is how the engineer agrees to it. The
simulation keeps running after the Simulator window closes. **Stop** beside the
Test heading in ClickNick's main window ends it. `clicknick-cli` still works
after that.

To see the machine's real state, ask the engineer for a PLC data file. In CLICK
they choose **PLC > Read Data from PLC > All > Save**, and in ClickNick's
Simulator they choose **PLC Data...**. The simulation starts over from the file,
and again each time the file is saved.

`tag set-physical` and `tag set-link` write into a tag's comment how an input
answers the machine's outputs. The Simulator reads them there.

### Propose changes

You propose each change. The engineer takes it into CLICK and decides when to
save.

First run `clicknick-cli rung list`, to check that ClickNick sees this project.
It lists the programs. `rung list main` lists the main program's rungs and their
comments. For a free address, run `clicknick-cli unused C` (the next free C),
`unused DS 3` (3 free DS in a row) or `unused C1031 C1414` (a free bit near each).

For tags, edit `src/plc/tags.py` and run `clicknick-cli tag apply`. It stages
only the rows that changed, as unsaved edits, and opens the Address Editor on its
Changed filter. For a single change, a `tag set-*` command does the same without
the file, such as `clicknick-cli "tag set-choices ExampleState IDLE:0 FILLING:1"`.
The engineer then clicks Sync in the Address Editor.

For rungs, edit `src/plc/` and then:

1. Run `clicknick-cli check`. It checks the program with the rules of
   **Tools > Check Program**, and prints any warning from the last build as a
   `NOTE:` line. It does not replace `rung apply`, which also refuses what CLICK
   cannot take.
2. Run `clicknick-cli rung diff`. It shows the rungs that your edits change, and
   why each one differs. It opens no window and stages nothing.
3. Run `clicknick-cli rung apply`. It exports `src/plc/` to `csv_output/` and opens
   Review Changes. `rung apply main` stages one program, and
   `rung apply main --select r3` one rung. Run it again to refresh or reopen the
   window.
4. The engineer follows each step in Review Changes: usually Copy, paste in
   CLICK, then Next. If it offers **Stage nicknames**, they click that first, then
   **Sync and Close** in the Address Editor. A difference that replaces several
   rungs is one step. The engineer selects all of them and pastes over them, with
   no delete.
5. The engineer saves in CLICK, and ClickNick builds this folder again.
6. Run `clicknick-cli rung verify`, as the next section says.

The lines in brackets at the end of a command's output count what waits. Tags go
from `staged` to `synced` when the engineer clicks Sync, before the save. Rungs
stay `staged` until CLICK's last save holds them. A copy to the clipboard does
not count as a paste.

A save in CLICK drops anything that the engineer has not taken in yet: rungs not
pasted and tags not synced. So never let the engineer save while edits wait.
When a change touches tags and rungs, ask the engineer which order they want:

- Together: apply the tags and the rungs, then save once.
- Tags first: apply the tags, Sync and save before you write any rung code.

If a save builds this folder again after `rung apply` but before the engineer
pastes, do this:

1. Run `clicknick-cli restore`.
2. Run `clicknick-cli rung diff`, and read the list. A rung that you did not edit
   may be the engineer's own change. Do not overwrite it. Put CLICK's version of
   that rung in `src/plc/` first.
3. Run `rung apply` again.

### After the save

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
"""


def workspace_guide(kind: WorkspaceKind) -> str:
    """Return ClickNick's guide for a workspace of *kind*, as Markdown."""
    where = _TEMPORARY if kind == "temporary" else _PERSISTENT
    return f"{_INTRO}\n{where}\n{_REST}"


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
