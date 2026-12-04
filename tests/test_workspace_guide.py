"""ClickNick's workspace guide and its permission in the workspace's .claude/settings.json."""

from __future__ import annotations

import json

import pytest

from clicknick.services.workspace_guide import (
    CLICKNICK_CLI_PERMISSION,
    allow_clicknick_cli,
    workspace_guide,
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
    guide = workspace_guide(kind)

    assert guide.startswith("## ClickNick\n")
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
        "backup/older/<time>/src/plc/",
    ]:
        assert command in guide, command


def _words(text: str) -> str:
    """Return *text* with every run of spaces and line breaks as one space."""
    return " ".join(text.split())


def test_only_the_temporary_guide_says_that_closing_click_deletes_the_folder():
    temporary = _words(workspace_guide("temporary"))
    persistent = _words(workspace_guide("persistent"))

    assert "When CLICK closes, it deletes the whole folder" in temporary
    assert "**Ladder > Compare with > Folder...**" in temporary
    assert "deletes the whole folder" not in persistent
    assert "When CLICK closes, the folder stays" in persistent


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_puts_the_costly_facts_first(kind):
    guide = workspace_guide(kind)

    headings = [line for line in guide.splitlines() if line.startswith("### ")]
    assert headings == [
        "### This folder",
        "### Simulation",
        "### Propose changes",
        "### After the save",
        "### Backups",
    ]
    this_folder = _words(guide.split("### Simulation")[0])
    assert "Each time the engineer saves in CLICK, ClickNick builds this folder again" in (
        this_folder
    )
    assert "ask them to save it before you edit `src/plc/`" in this_folder


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_says_what_overrides_pyrungs_steps(kind):
    guide = _words(workspace_guide(kind))

    # Simulate, not F5, and how to reach ClickNick's session when both run
    assert "click **Simulate** in ClickNick. Do not start a session with F5" in guide
    assert "`uv run pyrung live list`" in guide
    assert "starts with `clicknick-`. Pass that name with `--session`" in guide
    # The PLC data file goes in through PLC Data..., not run.py
    assert "Do not load the file in `run.py`. The next build replaces `run.py`." in guide
    # rung apply runs the export
    assert "It runs this folder's `project_to_csv.py`" in guide
    # The root nicknames.csv is CLICK's, and the agent edits tags.py
    assert "Read both, but do not edit them. To change a tag, edit `src/plc/tags.py`." in guide
    assert "clicknick-cli tag set-physical" in guide


@pytest.mark.parametrize("kind", ["temporary", "persistent"])
def test_each_guide_has_the_engineer_told_what_waits_before_a_save(kind):
    guide = _words(workspace_guide(kind))

    assert (
        "A save in CLICK drops every edit that the engineer has not taken in yet: rungs not "
        "pasted and tags not synced. Before the engineer saves, tell them which edits still "
        "wait."
    ) in guide
    assert "never let the engineer save" not in guide
    assert "decides when to save" not in guide
