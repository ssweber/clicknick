"""ClickNick's workspace guides and its permission in the workspace's .claude/settings.json."""

from __future__ import annotations

import json

import pytest

from clicknick.services.workspace_guide import (
    AGENTS_GUIDE,
    BUILD_FAILED_FILE,
    CLICKNICK_CLI_PERMISSION,
    GUIDE_FILES,
    README_GUIDE,
    agents_guide,
    allow_clicknick_cli,
    build_failed_text,
    readme_guide,
    write_guides,
)


def test_allow_adds_the_permission_once_and_keeps_pyrungs(tmp_path):
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(
        '{"permissions": {"allow": ["Bash(uv run pyrung live *)"]}, "model": "x"}',
        encoding="utf-8",
    )

    allow_clicknick_cli(settings)
    allow_clicknick_cli(settings)

    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["permissions"]["allow"] == ["Bash(uv run pyrung live *)", CLICKNICK_CLI_PERMISSION]
    assert data["model"] == "x"


def test_allow_writes_the_file_when_pyrung_wrote_none(tmp_path):
    settings = tmp_path / ".claude" / "settings.json"

    allow_clicknick_cli(settings)

    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data == {"permissions": {"allow": [CLICKNICK_CLI_PERMISSION]}}


@pytest.mark.parametrize("text", ["[]", '{"permissions": []}', '{"permissions": {"allow": "x"}}'])
def test_allow_refuses_a_file_of_another_shape(tmp_path, text):
    settings = tmp_path / "settings.json"
    settings.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError):
        allow_clicknick_cli(settings)


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_teaches_the_commands_that_pyrung_no_longer_names(kind):
    guide = agents_guide(kind)

    assert guide.startswith("# ClickNick\n")
    assert "ClickNick writes this file again on every build" in guide
    for command in [
        "clicknick-cli backup",
        "clicknick-cli restore",
        "clicknick-cli rung diff",
        "clicknick-cli rung apply",
        "clicknick-cli rung verify",
        "clicknick-cli rung list",
        "clicknick-cli check",
        "clicknick-cli tag apply",
        "clicknick-cli unused C",
        "**Simulate**",
        "**PLC Data...**",
        "**PLC Data... > Browse...**",
        "backup/older/<time>/src/plc/",
    ]:
        assert command in guide, command


def _words(text: str) -> str:
    """Return *text* with every run of spaces and line breaks as one space."""
    return " ".join(text.split())


def test_only_the_temporary_guides_say_that_closing_click_deletes_the_folder():
    temporary = _words(agents_guide("temporary"))
    persistent = _words(agents_guide("persistent"))

    assert "When CLICK closes, it deletes this whole folder" in temporary
    assert "When CLICK closes, it deletes the whole folder" in temporary
    assert "whole folder" not in persistent
    assert "When CLICK closes, the folder stays" in persistent
    assert "When CLICK closes, it deletes this folder" in _words(readme_guide("temporary"))
    assert "This folder stays when CLICK closes" in _words(readme_guide("persistent"))


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_puts_the_costly_facts_first(kind):
    guide = agents_guide(kind)

    headings = [line for line in guide.splitlines() if line.startswith("## ")]
    assert headings == [
        "## First",
        "## Reach ClickNick",
        "## This folder",
        "## Simulation",
        "## Where the program stops",
        "## Propose changes",
        "## After the save",
        "## Backups",
        "## A C-more panel",
    ]
    assert "https://pyrung.com/pycmore/" in guide
    first = _words(guide.split("## First")[1].split("## Reach ClickNick")[0])
    facts = [
        "When CLICK closes, it deletes this whole folder",
        "Each time the engineer saves in CLICK, ClickNick builds this folder again",
        "ask the engineer to click **Simulate**",
        "`clicknick-cli tag apply` and `clicknick-cli rung apply`",
    ]
    if kind == "persistent":
        assert facts[0] not in first
        facts = facts[1:]
    places = [first.find(fact) for fact in facts]
    assert -1 not in places, facts
    assert places == sorted(places)
    this_folder = _words(guide.split("## This folder")[1].split("## Simulation")[0])
    assert "ask them to save it before you edit `src/plc/`" in this_folder


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_says_what_overrides_pyrungs_steps(kind):
    guide = _words(agents_guide(kind))

    # pyrung's text will name F5, project_to_csv.py and the precedence rule, not ClickNick's
    assert "F5" not in guide
    assert "Where the two differ" not in guide
    assert "Before you run `uv run pyrung live`, ask the engineer to click **Simulate**" in guide
    # The PLC data file goes in through PLC Data..., not run.py
    assert "Do not load the file in `run.py`. The next build replaces `run.py`." in guide
    # rung apply runs the export
    assert "It runs this folder's `project_to_csv.py`" in guide
    # The root nicknames.csv is CLICK's, and the agent edits tags.py
    assert "Read both, but do not edit them. To change a tag, edit `src/plc/tags.py`." in guide
    assert "clicknick-cli tag set-physical" in guide


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_says_where_the_saved_states_are_and_to_read_the_note_first(kind):
    simulation = _words(agents_guide(kind).split("## Simulation")[1].split("## Propose")[0])

    assert (
        "When the engineer saves a PLC data file in ClickNick, ClickNick copies it to "
        "`tests/data/`, named for its date, kind and name, such as "
        "`2026-12-09-bug-infeed-stuck-after-jam-reset.csv`. "
        "The kind is `bug`, `startup` or `recipe`. A `.md` with the same name beside it says "
        "what the state is and what the engineer wants. Read it before you use the state."
    ) in simulation


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_says_where_the_program_stops_and_that_the_fix_goes_in_click(kind):
    stops = _words(agents_guide(kind).split("## Where the program stops")[1].split("## Propose")[0])

    assert "- `undecoded(...)` stands where ClickNick could not read the rung." in stops
    assert "The scan stops at a marker." in stops
    assert "In the main program the marker acts as an end, and in a subroutine as a return." in (
        stops
    )
    assert "`clicknick-cli check` lists each marker in a `NOTE:` line." in stops
    assert (
        "Never move a marker, and never delete one. A paste from Review Changes would then "
        "delete CLICK's rung. If the engineer asks, replace the marker with the rung's logic. "
        "The paste then replaces CLICK's rung with that logic."
    ) in stops
    assert (
        "Inside a For loop, and for a `next()`, the build writes an empty rung instead of a "
        "marker, and the Simulator refuses to run the program."
    ) in stops


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_says_that_an_as_drawn_rung_is_redrawn_in_click(kind):
    stops = _words(agents_guide(kind).split("## Where the program stops")[1].split("## Propose")[0])

    assert (
        "- `as_drawn(...)` stands where CLICK's Syntax Check refuses the rung, such as a rung "
        "with a bridge or a missing wire. It holds the rung's rows as CLICK drew them. The "
        "`comment(...)` above it says why CLICK refuses the rung."
    ) in stops
    assert "A rung inside a For loop that CLICK's Syntax Check refuses fails the build." in stops
    assert (
        "For an `as_drawn(...)` rung, the fix is to redraw the rung in CLICK until its Syntax "
        "Check passes, and to save."
    ) in stops
    assert (
        "`rung apply` writes the rung back as CLICK drew it, so Review Changes never offers an "
        "unchanged `as_drawn(...)` rung as a change."
    ) in stops
    # The rule about markers covers as_drawn() too: it is never moved or deleted
    assert stops.index("Never move a marker") < stops.index("For an `as_drawn(...)` rung")


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_says_what_the_failed_build_note_means(kind):
    guide = agents_guide(kind)
    first = _words(guide.split("## First")[1].split("## Reach ClickNick")[0])
    stops = _words(guide.split("## Where the program stops")[1].split("## Propose")[0])

    assert first.startswith(f"- If this folder holds `{BUILD_FAILED_FILE}`, read it")
    assert f"ClickNick writes `{BUILD_FAILED_FILE}` in this folder" in stops
    assert (
        "`src/plc/` and `csv/` are from an earlier build, and may not match CLICK's project"
        in stops
    )
    assert "Do not edit `src/plc/`, and do not run `tag apply` or `rung apply`." in stops
    assert "Tell the engineer the error." in stops


def test_the_failed_build_note_quotes_the_error_and_says_the_code_is_older():
    note = build_failed_text("ValueError: Conveyor rung 3 has a bridge.\n  Fix it in CLICK.")

    assert note.startswith("# The last build failed\n")
    assert "\n    ValueError: Conveyor rung 3 has a bridge.\n      Fix it in CLICK.\n" in note
    words = _words(note)
    assert (
        "`src/plc/` and `csv/` are from an earlier build, and may not match CLICK's project"
        in words
    )
    assert "Tell the engineer the error above." in words
    assert "ClickNick deletes this file when a build replaces `src/plc/` and `csv/`." in words


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_has_the_engineer_told_what_waits_before_a_save(kind):
    guide = _words(agents_guide(kind))

    assert (
        "A save in CLICK drops every edit that the engineer has not taken in yet: rungs not "
        "pasted and tags not synced. Before the engineer saves, tell them which edits still "
        "wait."
    ) in guide
    assert "never let the engineer save" not in guide
    assert "decides when to save" not in guide


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_the_engineers_note_is_short_and_says_to_save_in_click_last(kind):
    readme = readme_guide(kind)

    assert readme.startswith("# ClickNick\n")
    assert "ClickNick writes this file again on every build" in readme
    assert 5 <= len(readme.splitlines()) <= 10
    words = _words(readme)
    assert "click **Simulate** in ClickNick" in words
    assert "https://pyrung.com/clicknick/help/#review-changes" in words
    assert "Save in CLICK last." in words


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_write_guides_writes_both_files(tmp_path, kind):
    write_guides(tmp_path, kind)

    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(GUIDE_FILES)
    assert (tmp_path / AGENTS_GUIDE).read_text(encoding="utf-8") == agents_guide(kind)
    assert (tmp_path / README_GUIDE).read_text(encoding="utf-8") == readme_guide(kind)
