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


def test_only_the_temporary_guide_says_that_closing_click_deletes_the_folder():
    temporary = workspace_guide("temporary")
    persistent = workspace_guide("persistent")

    assert "deletes the\nwhole folder" in temporary
    assert "**Ladder > Compare with > Folder...**" in temporary
    assert "deletes the\nwhole folder" not in persistent
    assert "the folder stays" in persistent
