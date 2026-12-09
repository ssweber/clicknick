"""LiveServer runs queued commands on the Tk thread without waiting on dialogs."""

from __future__ import annotations

import shutil
from multiprocessing.connection import Client
from pathlib import Path
from types import SimpleNamespace

import pytest
from pyclickplc.addresses import get_addr_key
from pyclickplc.banks import DataType

from clicknick.connection_session import ClickConnection, ConnectionSession
from clicknick.data.address_store import AddressStore
from clicknick.live import session as live_session
from clicknick.live.dispatch import DispatchContext, dispatch
from clicknick.live.server import LiveServer, _Request
from clicknick.models.address_row import AddressRow
from clicknick.services.analysis_service import AnalysisService, AnalysisStatus
from clicknick.utils import mdb_operations


class MockDataSource:
    supports_used_field = True
    stored_row = staticmethod(mdb_operations.stored_row)
    file_path = "test.mdb"
    is_read_only = False
    is_database = True

    def __init__(self, rows=None) -> None:
        self._rows = rows or {}

    def load_all_addresses(self):
        return self._rows

    def save_changes(self, rows, changed_fields):
        return len(rows)


class CsvSource(MockDataSource):
    supports_used_field = False
    stored_row = staticmethod(mdb_operations.stored_row)
    file_path = "nicknames.csv"
    is_database = False


class FakeRoot:
    """Collects ``after`` callbacks. ``run_idle`` runs the ones that are due now."""

    def __init__(self) -> None:
        self.pending: list[tuple[int, object]] = []

    def after(self, ms, callback):
        self.pending.append((ms, callback))
        return f"after#{len(self.pending)}"

    def run_idle(self) -> None:
        due = [callback for ms, callback in self.pending if ms == 0]
        self.pending = [(ms, callback) for ms, callback in self.pending if ms != 0]
        for callback in due:
            callback()


def _edited_store(source: MockDataSource | None = None) -> AddressStore:
    store = AddressStore(source or MockDataSource())
    store.load_initial_data()
    with store.edit_session("edit") as session:
        session.set_field(get_addr_key("DS", 1), "nickname", "Level")
    return store


def _prompt(store: AddressStore) -> tuple[str, list[str]]:
    """Run prompt-save on *store*. Return the reply and the text of each dialog shown."""
    shown: list[str] = []
    ctx = DispatchContext(store=store, show_save_prompt=lambda _title, text: shown.append(text))
    return dispatch(ctx, "prompt-save"), shown


@pytest.mark.parametrize(
    ("source", "advice"),
    [
        (MockDataSource(), "Sync them there to write them to CLICK's database."),
        (CsvSource(), "Save them there to write them to the CSV file."),
    ],
)
def test_prompt_save_says_sync_or_save_for_the_data_loaded(source, advice):
    reply, shown = _prompt(_edited_store(source))

    assert reply == "prompted: 1 row with unsaved edits"
    assert shown == [f"1 row in the Address Editor has unsaved edits.\n\n{advice}"]


def test_prompt_save_does_not_blame_the_edits_for_errors_in_other_rows():
    duplicate = {
        get_addr_key("DS", address): AddressRow(memory_type="DS", address=address, nickname="Dup")
        for address in (7, 8)
    }
    store = _edited_store(MockDataSource(duplicate))  # The edit is to DS1, which has no error.

    with pytest.raises(ValueError) as refused:
        _prompt(store)

    assert str(refused.value) == (
        "The Address Editor shows errors in 2 rows. Sync writes nothing while any row has an"
        " error. Fix those rows first."
    )


def test_prompt_save_answers_before_the_dialog_opens(monkeypatch):
    shown: list[str] = []
    monkeypatch.setattr(
        "tkinter.messagebox.showinfo", lambda title, _message, **_kw: shown.append(title)
    )
    root = FakeRoot()
    store = _edited_store()
    server = LiveServer(root, lambda: store, lambda: None)
    first, second = _Request("prompt-save"), _Request("prompt-save")
    server._queue.put(first)
    server._queue.put(second)

    server._drain()

    assert first.done.is_set() and first.result == "prompted: 1 row with unsaved edits"
    assert second.done.is_set()
    assert shown == []
    root.run_idle()
    assert shown == ["Unsaved Changes"]  # one dialog, not one per request


def test_commands_know_whether_click_saved_the_project(tmp_path: Path):
    server = LiveServer(
        FakeRoot(), lambda: None, lambda: None, get_mdb_path=lambda: tmp_path / "SC_.mdb"
    )
    assert server._build_context().project_saved is False

    (tmp_path / "Scr1.tmp").write_text("saved", encoding="utf-8")

    assert server._build_context().project_saved is True


def _analysis(*, analysis_tags: dict[str, int], workspace_tags: dict[str, int]):
    """Return a build that published the workspace with new names and then failed to analyse it."""
    return SimpleNamespace(
        is_available=bool(analysis_tags),
        tag_to_addr_key=analysis_tags,
        project_tag_to_addr_key=workspace_tags,
    )


def test_commands_find_tags_by_the_workspaces_names():
    level = get_addr_key("DS", 1)
    analysis = _analysis(analysis_tags={"Level": level}, workspace_tags={"Tank_Level": level})
    server = LiveServer(FakeRoot(), _edited_store, lambda: None, get_analysis=lambda: analysis)

    assert dispatch(server._build_context(), "get Tank_Level").startswith("Tank_Level (staged):")
    with pytest.raises(ValueError):
        dispatch(server._build_context(), "get Level")


def test_commands_find_a_system_point_by_its_nickname():
    sd21 = get_addr_key("SD", 21)
    row = AddressRow(memory_type="SD", address=21, nickname="RinseMonth", data_type=DataType.INT)
    store = _edited_store(MockDataSource({sd21: row}))
    analysis = _analysis(analysis_tags={}, workspace_tags={"rtc.month": sd21})
    server = LiveServer(FakeRoot(), lambda: store, lambda: None, get_analysis=lambda: analysis)

    for name in ("RinseMonth", "rtc.month", "SD21"):
        assert "RinseMonth" in dispatch(server._build_context(), f"get {name}")
    with pytest.raises(ValueError):
        dispatch(server._build_context(), "get Level")


def test_commands_find_tags_when_only_the_workspace_was_built():
    level = get_addr_key("DS", 1)
    analysis = _analysis(analysis_tags={}, workspace_tags={"Tank_Level": level})
    server = LiveServer(FakeRoot(), _edited_store, lambda: None, get_analysis=lambda: analysis)

    assert dispatch(server._build_context(), "get Tank_Level").startswith("Tank_Level (staged):")


@pytest.mark.parametrize("address", ["DS1u", "DS\u0661", "XD1u"])
def test_an_address_click_refuses_is_not_an_address(address):
    """A stray ``u`` or a non-ASCII digit is refused as CLICK refuses it, not read as DS1."""
    server = LiveServer(FakeRoot(), _edited_store, lambda: None)

    assert dispatch(server._build_context(), "get DS1").startswith("DS1 (staged):")
    assert dispatch(server._build_context(), "get XD0u").startswith("XD0u:")
    with pytest.raises(ValueError):
        dispatch(server._build_context(), f"get {address}")


def test_set_stores_and_reports_a_nickname_without_its_edge_spaces():
    store = _edited_store()
    server = LiveServer(FakeRoot(), lambda: store, lambda: None)

    reply = dispatch(server._build_context(), "set DS2 nickname ' Pump '")

    assert reply.startswith("OK: DS2 nickname = 'Pump' (staged change)")
    assert store.visible_state[get_addr_key("DS", 2)].nickname == "Pump"


_READING = "ClickNick is still reading CLICK's database. Try again when it has finished"
_NOT_LOADED = (
    "ClickNick has not loaded CLICK's database for this project. Select the window in the "
    "CLICK Windows list to load it"
)
_DATABASE_OFF = "Database access is off, because CLICKNICK_DB_BACKEND is set to none (CSV mode)"


class _GoneAnalysis:
    """An analysis whose build finished and whose workspace folder is not on disk."""

    status = AnalysisStatus.READY
    error = None
    is_available = False
    project_tag_to_addr_key: dict = {}

    def __init__(self, project_dir: Path) -> None:
        self.project_dir = project_dir


def _session_in(state: str, monkeypatch, tmp_path: Path) -> ConnectionSession | None:
    """Return the session of a window in *state*, or None for "no window".

    In the "folder gone" state, the workspace folder is *tmp_path*/gone, which does not exist.
    """
    if state == "no window":
        return None
    session = ConnectionSession(ClickConnection("1", 2, "Main.ckp"))
    if state == "reading":
        session.begin_load()
    elif state == "access off":
        monkeypatch.setenv("CLICKNICK_DB_BACKEND", "none")
    elif state != "load failed":
        session.has_database = True
    if state == "building":
        session.analysis = AnalysisService()
        session.analysis.mark_building()
    elif state == "build cleared":
        # invalidate() leaves an analysis with no workspace, as when the user pairs another one
        session.analysis = AnalysisService()
        session.analysis.invalidate()
    elif state == "folder gone":
        session.analysis = _GoneAnalysis(tmp_path / "gone")  # type: ignore[assignment]
    elif state.startswith("failed"):
        session.analysis = AnalysisService()
        session.analysis.mark_failed("no Scr*.tmp files" if state == "failed with reason" else "")
    return session


def _server(session: ConnectionSession | None, store: AddressStore | None) -> LiveServer:
    """Return a LiveServer wired to *session* the way ClickNickApp wires it."""
    return LiveServer(
        FakeRoot(),
        lambda: store,
        lambda: None,
        get_analysis=lambda: session.analysis if session else None,
        get_session=lambda: session,
    )


@pytest.mark.parametrize(
    ("state", "advice"),
    [
        ("no window", "Connect to a CLICK window, or use File > Load Nicknames from CSV."),
        ("reading", f"{_READING}."),
        ("access off", f"{_DATABASE_OFF}. Use File > Load Nicknames from CSV."),
        ("load failed", f"{_NOT_LOADED}, or use File > Load Nicknames from CSV."),
    ],
)
def test_without_addresses_a_command_says_why(monkeypatch, tmp_path, state, advice):
    """With a window connected, no addresses means that its database is loading or not loaded.

    Only with no window connected does the reply say to connect.
    """
    server = _server(_session_in(state, monkeypatch, tmp_path), store=None)

    with pytest.raises(ValueError) as caught:
        server.dispatch_now("get DS1")

    assert str(caught.value) == f"ClickNick has no addresses loaded. {advice}"


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ("no window", "There is no workspace. Connect to a CLICK window first."),
        ("reading", f"There is no workspace. {_READING}."),
        ("access off", f"There is no workspace. {_DATABASE_OFF}."),
        ("load failed", f"There is no workspace. {_NOT_LOADED}."),
        (
            "not started",
            "There is no workspace. ClickNick has not started building the workspace. Save the"
            " project in CLICK, then try again.",
        ),
        (
            "build cleared",
            "There is no workspace. ClickNick has not started building the workspace. Save the"
            " project in CLICK, then try again.",
        ),
        (
            "building",
            "ClickNick is rebuilding the workspace from CLICK. Try again when it finishes.",
        ),
        ("failed with reason", "Could not build the workspace: no Scr*.tmp files"),
        ("failed without reason", "Could not build the workspace."),
        (
            "folder gone",
            "The workspace folder {gone} is gone. Use Workspace > Reload from CLICK.",
        ),
    ],
)
def test_without_a_workspace_a_command_says_why(monkeypatch, tmp_path, state, reason):
    """A command that needs the workspace gives the reason that ClickNick's windows give.

    It says to connect only when no window is connected. The windows have no reason for a
    workspace folder that was deleted after its build, so the reply names the folder.
    """
    server = _server(_session_in(state, monkeypatch, tmp_path), store=_edited_store(CsvSource()))

    with pytest.raises(ValueError) as caught:
        server.dispatch_now("rung list")

    assert str(caught.value) == reason.replace("{gone}", str(tmp_path / "gone"))


def test_the_reason_follows_the_connected_session():
    """The server reads the session each time, so the reply follows a connect."""
    sessions: list[ConnectionSession] = []
    server = LiveServer(
        FakeRoot(),
        lambda: None,
        lambda: None,
        get_session=lambda: sessions[-1] if sessions else None,
    )
    with pytest.raises(ValueError, match="Connect to a CLICK window"):
        server.dispatch_now("get DS1")

    sessions.append(ConnectionSession(ClickConnection("1", 2, "Main.ckp")))
    sessions[-1].begin_load()

    with pytest.raises(ValueError) as caught:
        server.dispatch_now("get DS1")
    assert str(caught.value) == f"ClickNick has no addresses loaded. {_READING}."


PORT_FILE = "clicknick-live.port"


def _advertiser(folder: Path, port: int = 12345, label: str | None = None) -> LiveServer:
    server = LiveServer(
        FakeRoot(),
        lambda: None,
        lambda: folder,
        get_session_label=lambda: label,
        get_workspace_dir=lambda: folder / f"workspace {port}",
    )
    server._port = port
    return server


def _port_in(folder: Path) -> int | None:
    contents = live_session.read_port_file(folder / PORT_FILE)
    return None if contents is None else contents.port


def _dead_owner_text() -> str:
    """Return a port file with this process's id and an earlier start time."""
    own = live_session.own_port_file(54321)
    return own._replace(started=own.started - 1).to_text()


@pytest.mark.parametrize("broken", [None, "", "54321", "garbage", b"\xff", "dead owner"])
def test_a_port_file_without_a_running_owner_is_written_again(tmp_path: Path, broken):
    server = _advertiser(tmp_path, label="Conveyor")
    server._refresh_advertisement()
    port_file = tmp_path / PORT_FILE
    if broken is None:
        port_file.unlink()
    elif isinstance(broken, bytes):
        port_file.write_bytes(broken)
    else:
        text = _dead_owner_text() if broken == "dead owner" else broken
        port_file.write_text(text, encoding="utf-8")
    (tmp_path / "clicknick-live.label").write_text("Other", encoding="utf-8")

    server._refresh_advertisement()

    assert _port_in(tmp_path) == 12345
    assert live_session.label_for_dir(tmp_path) == "Conveyor"


def test_two_running_servers_do_not_overwrite_each_other(tmp_path: Path):
    first = _advertiser(tmp_path, 11111)
    second = _advertiser(tmp_path, 22222)
    first._refresh_advertisement()
    second._refresh_advertisement()

    first._refresh_advertisement()

    assert _port_in(tmp_path) == 22222
    workspace = live_session.workspace_for_port_file(tmp_path / PORT_FILE)
    assert workspace == tmp_path / "workspace 22222"


def test_a_server_that_closes_leaves_another_servers_files(tmp_path: Path):
    first = _advertiser(tmp_path, 11111)
    second = _advertiser(tmp_path, 22222, label="Conveyor")
    first._refresh_advertisement()
    second._refresh_advertisement()

    first.stop()

    assert _port_in(tmp_path) == 22222
    assert live_session.label_for_dir(tmp_path) == "Conveyor"
    second.stop()
    assert list(tmp_path.iterdir()) == []


def test_an_error_in_the_file_check_does_not_end_the_loop(tmp_path: Path, monkeypatch):
    server = _advertiser(tmp_path)
    server._refresh_advertisement()

    def fail(path):
        raise PermissionError(path)

    with monkeypatch.context() as patch:
        patch.setattr("clicknick.live.server.read_port_file", fail)
        server._refresh_advertisement()
    (tmp_path / PORT_FILE).unlink()
    assert len(server._root.pending) == 2

    server._root.pending[-1][1]()

    assert _port_in(tmp_path) == 12345


def test_a_folder_that_click_removed_is_not_created(tmp_path: Path):
    folder = tmp_path / "CLICK (00000001)"
    folder.mkdir()
    server = _advertiser(folder)
    server._refresh_advertisement()
    shutil.rmtree(folder)

    server._refresh_advertisement()

    assert not folder.exists()
    folder.mkdir()
    server._refresh_advertisement()
    assert _port_in(folder) == 12345


def test_the_fallback_folder_is_created():
    folder = live_session.fallback_dir()
    server = _advertiser(folder)
    server._refresh_advertisement()
    shutil.rmtree(folder)

    server._refresh_advertisement()

    assert _port_in(folder) == 12345


def test_clients_can_connect_while_a_command_runs(tmp_path: Path):
    server = LiveServer(FakeRoot(), lambda: None, lambda: tmp_path)
    server.start()
    clients = []
    try:
        clients.append(Client(("localhost", server.port), family="AF_INET"))
        clients[0].send_bytes(b"ping")
        request = server._queue.get(timeout=5)
        for _ in range(8):
            clients.append(Client(("localhost", server.port), family="AF_INET"))
        request.result = "done"
        request.done.set()
        assert clients[0].recv_bytes() == b"done"
    finally:
        for client in clients:
            client.close()
        server.stop()


def test_a_failed_accept_does_not_stop_the_server(tmp_path: Path):
    server = LiveServer(FakeRoot(), lambda: None, lambda: tmp_path)
    accepts = []

    class ResetListener:
        def accept(self):
            accepts.append(None)
            if len(accepts) > 1:
                server._stop.set()
            raise ConnectionResetError

    server._listener = ResetListener()

    server._accept_loop()

    assert len(accepts) == 2


def test_a_label_that_cannot_be_written_does_not_hide_the_app(tmp_path: Path):
    (tmp_path / "clicknick-live.label").mkdir()  # Neither a write nor an unlink works on a folder
    server = LiveServer(FakeRoot(), lambda: None, lambda: tmp_path)
    server._port = 12345

    server._refresh_advertisement()

    assert (tmp_path / "clicknick-live.port").is_file()
