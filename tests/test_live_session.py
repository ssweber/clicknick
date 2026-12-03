"""Live-session metadata keeps process discovery separate from workspace paths."""

import socket
import subprocess
import sys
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


def _only_dir(monkeypatch, folder: Path) -> Path:
    monkeypatch.setattr(session, "iter_session_dirs", lambda: [folder])
    return folder / session.PORT_FILENAME


@pytest.mark.parametrize("data", [b"12345", b"", b"garbage", b"1 2 3 4", b"\xff"])
def test_a_port_file_that_cannot_be_read_is_skipped_and_kept(
    tmp_path: Path, monkeypatch, data: bytes
) -> None:
    port_file = _only_dir(monkeypatch, tmp_path)
    port_file.write_bytes(data)

    assert session.find_sessions() == []
    assert port_file.read_bytes() == data


def test_a_running_owner_is_found_even_if_its_port_does_not_answer(
    tmp_path: Path, monkeypatch
) -> None:
    port_file = _only_dir(monkeypatch, tmp_path)
    port_file.write_text(session.own_port_file(1).to_text(), encoding="utf-8")

    assert session.find_sessions() == [("standalone", 1, port_file)]


def test_a_process_that_ended_has_no_start_time() -> None:
    with subprocess.Popen(
        [sys.executable, "-c", "input()"], stdin=subprocess.PIPE, text=True
    ) as process:
        assert session.process_start_time(process.pid) is not None
        process.communicate("\n")
        # Popen still has a handle to the process here.
        assert session.process_start_time(process.pid) is None


@pytest.mark.parametrize("reused_pid", [False, True])
def test_a_dead_owners_port_is_skipped_when_another_program_listens_on_it(
    tmp_path: Path, monkeypatch, reused_pid: bool
) -> None:
    port_file = _only_dir(monkeypatch, tmp_path)
    with socket.create_server(("localhost", 0)) as other_program:
        own = session.own_port_file(other_program.getsockname()[1])
        dead = own._replace(started=own.started - 1) if reused_pid else own._replace(pid=0)
        port_file.write_text(dead.to_text(), encoding="utf-8")

        assert session.find_sessions() == []
