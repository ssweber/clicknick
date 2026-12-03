"""Live-session metadata keeps process discovery separate from workspace paths."""

from pathlib import Path

import pytest

from clicknick.live import session
from clicknick.live.session import WORKSPACE_FILENAME, workspace_for_port_file


def test_workspace_metadata_is_read_beside_port_file(tmp_path: Path) -> None:
    port_file = tmp_path / "clicknick-live.port"
    port_file.write_text("12345", encoding="utf-8")
    workspace = tmp_path.parent / "Example Workspace"
    (tmp_path / WORKSPACE_FILENAME).write_text(str(workspace), encoding="utf-8")

    assert workspace_for_port_file(port_file) == workspace


def test_missing_workspace_metadata_means_building(tmp_path: Path) -> None:
    port_file = tmp_path / "clicknick-live.port"

    assert workspace_for_port_file(port_file) is None


@pytest.mark.parametrize("text", ["12345", ""])
def test_a_port_file_that_does_not_answer_is_skipped_and_kept(
    tmp_path: Path, monkeypatch, text: str
) -> None:
    port_file = tmp_path / session.PORT_FILENAME
    port_file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(session, "iter_session_dirs", lambda: [tmp_path])
    monkeypatch.setattr(session, "_is_port_alive", lambda port: False)

    assert session.find_sessions() == []
    assert port_file.read_text(encoding="utf-8") == text
