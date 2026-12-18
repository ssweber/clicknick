"""Cover the simulator settings file: its format, where it lives and restoring it onto hardware."""

from __future__ import annotations

import pytest

from clicknick.services.physical_response import response
from clicknick.services.project_workspace import WorkspaceMissingError
from clicknick.services.sim_state import (
    BenchLink,
    SimulatorState,
    adopt_snapshot,
    app_data_state_path,
    dump_state,
    load_state,
    plc_data_entry,
    plc_data_path,
    restore_state,
    save_state,
    settle_state_file,
    waiting_link_text,
    workspace_state_path,
)


def _state() -> SimulatorState:
    return SimulatorState(
        switches={"X001": True, "X102": False},
        momentary=frozenset({"X002"}),
        analog={"DF1": 4.5},
        forces={"Y001": True, "DS10": 7, "TXT1": "A"},
        links={
            "X002": BenchLink("Y001", response=response(on_delay="2s", off_delay="500ms")),
            "X003": BenchLink(None, enabled=False),
            "DF1": BenchLink("Y002", response=response(ramp_on="0.8", ramp_off="-0.05")),
            "X004": BenchLink("DS1", trigger=2, response=response(on_delay="1s")),
            "X005": BenchLink("Y003", response=response(timed="200ms", maintained=True)),
            "X006": BenchLink("Y004", response=response(toggle=True)),
        },
        bench_wiring=False,
        run_hint_seen=True,
        modbus_port=5020,
        modules=("cpu:C2-03CPU", "expansion1:C2-16DR"),
        plc_data="tests/data/2026-12-09-bug-infeed-stuck.csv",
        plc_data_mtime=1765290720.5,
    )


def test_round_trip(tmp_path):
    path = tmp_path / "sim" / "state.toml"
    save_state(path, _state())
    assert load_state(path) == _state()


def test_a_state_with_no_plc_data_file_writes_no_plc_data_line():
    assert "plc_data" not in dump_state(SimulatorState())
    assert 'plc_data = "tests/data/a.csv"' in dump_state(
        SimulatorState(plc_data="tests/data/a.csv")
    )


def test_a_plc_data_file_in_the_workspace_is_named_relative_to_it(tmp_path):
    workspace = tmp_path / "ws"
    inside = workspace / "tests" / "data" / "a.csv"
    outside = tmp_path / "stick" / "data.csv"

    assert plc_data_entry(inside, workspace) == "tests/data/a.csv"
    assert plc_data_entry(outside, workspace) == str(outside.resolve())
    assert plc_data_path("tests/data/a.csv", workspace) == inside
    assert plc_data_path(str(outside.resolve()), workspace) == outside.resolve()


def test_missing_file_is_an_empty_state(tmp_path):
    assert load_state(tmp_path / "nope.toml") == SimulatorState()


def test_malformed_entries_are_skipped(tmp_path):
    path = tmp_path / "state.toml"
    path.write_text(
        "modbus_port = 99999\nrun_hint_seen = 'yes'\n"
        "[switches]\nx1 = true\nnot_an_address = true\nX003 = 1\n"
        "[analog]\nDF2 = true\nDF3 = 2\n"
        "[input_modes]\nX004 = 'momentary'\nX005 = 'other'\n",
        encoding="utf-8",
    )
    state = load_state(path)
    assert state.switches == {"X001": True}
    assert state.analog == {"DF3": 2.0}
    assert state.momentary == frozenset({"X004"})
    assert state.modbus_port == 502
    assert state.run_hint_seen is False


def test_dump_sorts_addresses_in_address_order():
    text = dump_state(SimulatorState(switches={"X101": True, "X002": True, "X010": True}))
    assert text.index("X002") < text.index("X010") < text.index("X101")


def test_without_workspace_state_lives_in_app_data(tmp_path):
    located = settle_state_file("Line 1", None, app_data_root=tmp_path)
    assert located.path == app_data_state_path("Line 1", root=tmp_path)
    assert located.notice is None


def test_unsafe_plc_name_is_a_safe_file_name(tmp_path):
    assert app_data_state_path('a/b:c*"', root=tmp_path).name == "a_b_c__.toml"


def test_pairing_a_workspace_moves_the_app_data_file(tmp_path):
    app_root = tmp_path / "app"
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / ".clicknick.toml").write_text("", encoding="utf-8")
    save_state(app_data_state_path("PLC", root=app_root), _state())

    located = settle_state_file("PLC", workspace, app_data_root=app_root)

    assert located.path == workspace / "simulator.toml"
    assert located.notice is None
    assert load_state(located.path) == _state()
    assert not app_data_state_path("PLC", root=app_root).exists()


def test_pairing_a_folder_that_is_not_a_workspace_moves_nothing(tmp_path):
    app_root = tmp_path / "app"
    gone = tmp_path / "gone"
    bare = tmp_path / "bare"
    bare.mkdir()
    save_state(app_data_state_path("PLC", root=app_root), _state())

    for workspace in (gone, bare):
        with pytest.raises(WorkspaceMissingError, match="Find Existing"):
            settle_state_file("PLC", workspace, app_data_root=app_root)

    assert not gone.exists(), "the workspace folder is never made again"
    assert list(bare.iterdir()) == []
    assert load_state(app_data_state_path("PLC", root=app_root)) == _state()


def test_saving_into_a_workspace_that_is_gone_writes_nothing(tmp_path):
    workspace = tmp_path / "ws"
    with pytest.raises(WorkspaceMissingError):
        save_state(workspace_state_path(workspace), _state(), workspace=workspace)
    assert not workspace.exists()

    workspace.mkdir()
    (workspace / ".clicknick.toml").write_text("", encoding="utf-8")
    save_state(workspace_state_path(workspace), _state(), workspace=workspace)
    assert load_state(workspace_state_path(workspace)) == _state()


def test_existing_workspace_file_wins_and_user_is_told(tmp_path):
    app_root = tmp_path / "app"
    workspace = tmp_path / "ws"
    workspace.mkdir()
    save_state(app_data_state_path("PLC", root=app_root), _state())
    theirs = SimulatorState(switches={"X009": True})
    save_state(workspace / "simulator.toml", theirs)

    located = settle_state_file("PLC", workspace, app_data_root=app_root)

    assert located.path == workspace / "simulator.toml"
    assert located.notice and "already had simulator settings" in located.notice
    assert load_state(located.path) == theirs
    assert not app_data_state_path("PLC", root=app_root).exists()


def test_restore_keeps_only_analog_values_the_hardware_provides():
    result = restore_state(_state(), analog_inputs=[], modules=("cpu:C2-03CPU",))
    # A switch on X102 stays, though no module has X102.
    assert result.state.switches == _state().switches
    assert result.state.momentary == _state().momentary
    assert result.state.analog == {}
    # Forces may target any address, so they all survive.
    assert result.state.forces == _state().forces
    assert result.dropped == ("DF1",)
    assert result.hardware_changed is True
    assert result.state.modules == ("cpu:C2-03CPU",)


def test_restore_on_unchanged_hardware_drops_nothing():
    state = _state()
    result = restore_state(state, analog_inputs=["DF1"], modules=state.modules)
    assert result.dropped == ()
    assert result.hardware_changed is False
    assert result.state == state


def test_snapshot_wins_for_maintained_inputs_and_analog_values():
    state = SimulatorState(
        switches={"X001": True, "X009": True}, momentary=frozenset({"X002"}), forces={"Y1": 1}
    )
    adopted = adopt_snapshot(
        state,
        {"X001": False, "X002": True, "X003": True, "DF1": 2, "DF2": True},
        inputs=["X001", "X002", "X003"],
        analog_inputs=["DF1", "DF2"],
    )
    assert adopted.switches == {"X003": True, "X009": True}
    assert adopted.analog == {"DF1": 2.0}
    assert adopted.forces == state.forces


def test_an_analog_value_click_cannot_show_keeps_the_input_as_it_was():
    state = SimulatorState(analog={"DF1": 4.0})
    adopted = adopt_snapshot(
        state,
        {"DF1": float("nan"), "DF2": float("nan"), "DF3": 1.5},
        inputs=[],
        analog_inputs=["DF1", "DF2", "DF3"],
    )
    assert adopted.analog == {"DF1": 4.0, "DF3": 1.5}


def test_malformed_links_are_skipped(tmp_path):
    path = tmp_path / "state.toml"
    path.write_text(
        "[links]\n"
        "x2 = {enable = 'y1', on_delay = '2s'}\n"
        "X003 = {enable = 'nowhere', on_delay = '2s'}\n"
        "X004 = {enable = 'Y001'}\n"
        "X005 = 'Y001'\n"
        "X006 = {cut = true}\n",
        encoding="utf-8",
    )
    state = load_state(path)
    assert state.links == {
        "X002": BenchLink("Y001", response=response(on_delay="2s")),
        "X006": BenchLink(None),
    }
    # ClickNick reports a link on something that is not an address, because it cannot read it.
    assert state.unread_links == (
        ("X003", "its enable nowhere is not a CLICK address"),
        ("X004", "it has no response"),
    )


def test_forces_and_links_not_on_an_address_are_reported(tmp_path):
    path = tmp_path / "state.toml"
    path.write_text(
        "[forces]\nStart = true\nY001 = true\n[links]\nProx = {enable = 'Y001', on_delay = '1s'}\n",
        encoding="utf-8",
    )
    state = load_state(path)
    assert state.forces == {"Y001": True}
    assert state.unread_forces == ("Start",)
    assert state.links == {}
    assert state.unread_links == (("Prox", "it is not a CLICK address"),)


def test_an_older_profile_link_is_read_through_pyrungs_upgrade(tmp_path):
    path = tmp_path / "state.toml"
    path.write_text(
        "[links]\n"
        "X002 = {enable = 'Y001', profile = 'pulse:on_dwell=8ms|off_dwell=9ms'}\n"
        "DF1 = {enable = 'Y002', profile = 'approach:toward=Oven_SP|rate=0.3'}\n"
        "DF2 = {enable = 'Y003', profile = 'unknown:a=1'}\n"
        "DF3 = {enable = 'Y004', profile = 'approach:toward=180'}\n"
        "DF4 = {enable = 'Y005', profile = 'ramp:up=1]x'}\n",
        encoding="utf-8",
    )
    state = load_state(path)
    assert state.links == {
        "X002": BenchLink("Y001", response=response(flasher_on="8ms", flasher_off="9ms")),
        "DF1": BenchLink("Y002", response=response(approach_to="Oven_SP", approach_rate="0.3")),
    }
    # ClickNick reports a token that no upgrade reads. It does not drop the token silently.
    assert dict(state.unread_links) == {
        "DF2": "the old setting profile=unknown:a=1 has no upgrade",
        "DF3": "the old setting profile=approach:toward=180 has no upgrade",
        "DF4": "the old setting profile=ramp:up=1]x has no upgrade",
    }
    # Saving writes the current keys.
    assert "flasher_on" in dump_state(load_state(path))


def test_a_hand_written_number_is_read_and_a_bad_value_reported(tmp_path):
    path = tmp_path / "state.toml"
    path.write_text(
        "[links]\n"
        "DF1 = {enable = 'Y001', ramp_on = 0.8, ramp_off = 2}\n"
        "X001 = {enable = 'Y002', on_delay = '2'}\n",
        encoding="utf-8",
    )
    state = load_state(path)
    assert state.links == {"DF1": BenchLink("Y001", response=response(ramp_on="0.8", ramp_off="2"))}
    ((address, reason),) = state.unread_links
    assert address == "X001" and reason.startswith("on_delay:")
    assert "X001" not in dump_state(state)


def test_an_older_profile_runs_through_every_migration_in_order(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from pyrung.click import MIGRATIONS

    from clicknick.services import sim_state

    # An invented older form. The first migration turns it into the ramp form.
    older = SimpleNamespace(
        rewrite_token=lambda token: "profile=ramp:up=0.8" if token == "profile=older:x" else None
    )
    monkeypatch.setattr(sim_state, "MIGRATIONS", (older, *MIGRATIONS))
    path = tmp_path / "state.toml"
    path.write_text("[links]\nDF1 = {enable = 'Y001', profile = 'older:x'}\n", encoding="utf-8")
    assert load_state(path).links == {"DF1": BenchLink("Y001", response=response(ramp_on="0.8"))}


@pytest.mark.parametrize(
    ("link", "end", "text"),
    [
        (
            BenchLink("Y001", response=response(on_delay="1s")),
            "enable",
            "Link waiting. No rung in the simulation uses Y001 yet, so the bench link does "
            "nothing. It applies once the simulation runs a program with a rung that uses Y001.",
        ),
        (
            BenchLink("Y001", response=response(on_delay="1s")),
            "both",
            "Link waiting. No rung in the simulation uses X003 or Y001 yet, so the bench link "
            "does nothing. It applies once the simulation runs a program with rungs that use "
            "X003 and Y001.",
        ),
        (
            BenchLink(None),
            "feedback",
            "Cut waiting. No rung in the simulation uses X003 yet, so the cut does nothing. It "
            "applies once the simulation runs a program that links X003.",
        ),
    ],
    ids=["enable", "both", "cut"],
)
def test_a_waiting_link_says_which_end_no_rung_uses(link, end, text):
    assert waiting_link_text("X003", link, end) == text
