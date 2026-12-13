"""Capability status reported by the ClickNick live CLI."""

from __future__ import annotations

from enum import Enum
from pathlib import Path
from types import SimpleNamespace

import pytest

from clicknick.live.dispatch import DispatchContext, _status_footer, dispatch


def _hardware(tmp_path: Path, project_ini: str | None) -> str:
    """Run ``hardware`` against a connected project whose Project.ini holds *project_ini*."""
    path = tmp_path / "Project.ini"
    if project_ini is not None:
        path.write_text(project_ini, encoding="utf-8")
    session = SimpleNamespace(project_ini=path)
    return dispatch(DispatchContext(get_session=lambda: session), "hardware")


def test_hardware_gives_the_addresses_of_each_module(tmp_path: Path) -> None:
    """Slot 1 starts at X021, not X009, so counts alone would mislead."""
    project_ini = (
        "[PLCName]\nPLCName=Sorter\n"
        "[SystemConfig]\nItem1=200\nItem10=8194\nItem11=8194\nItem2=999\nItem3=160\n"
    )

    assert _hardware(tmp_path, project_ini) == (
        "PLC name: Sorter\n"
        "CPU: C2-02CPU-2\n"
        "slot 0: C2-14D2 (X001-X008; Y001-Y006)\n"
        "slot 1: C2-14D2 (X021-X028; Y021-Y026)\n"
        "expansion 1: unknown module (ID 999)\n"
        "expansion 2: C0-04AD (4 analog inputs, no DF assigned)"
    )


def test_hardware_names_an_empty_option_slot(tmp_path: Path) -> None:
    result = _hardware(tmp_path, "[SystemConfig]\nItem1=198\nItem10=8192\n")

    assert result == "PLC name: (none)\nCPU: C2-03CPU\nslot 0: empty (C2-FILL)"


def test_hardware_says_why_it_lists_no_slots_for_an_unknown_cpu(tmp_path: Path) -> None:
    result = _hardware(tmp_path, "[SystemConfig]\nItem1=300\nItem2=8194\nItem10=8194\n")

    assert result == (
        "PLC name: (none)\n"
        "CPU: unknown module (ID 300)\n"
        "expansion 1: C2-14D2 (X101-X108; Y101-Y106)\n"
        "ClickNick does not know this CPU, so it cannot tell how many option slots it has."
        " The option slots are not listed."
    )


def test_hardware_gives_the_df_of_each_assigned_analog_channel(tmp_path: Path) -> None:
    channel = "0,0,0,0,0,0,{}"
    project_ini = (
        "[SystemConfig]\nItem1=198\nItem2=160\n"
        "[SystemConfigData]\nItem2=hdr\t"
        + "\t".join(channel.format(df) for df in ("DF1", "", "DF3", ""))
        + "\n"
    )

    assert _hardware(tmp_path, project_ini).splitlines()[-1] == (
        "expansion 1: C0-04AD (analog inputs DF1, -, DF3, -)"
    )


def test_hardware_gives_counts_when_the_channel_data_is_malformed(tmp_path: Path) -> None:
    project_ini = (
        "[SystemConfig]\nItem1=198\nItem10=8192\nItem2=160\n[SystemConfigData]\nItem2=hdr\tbroken\n"
    )

    lines = _hardware(tmp_path, project_ini).splitlines()

    assert lines[1:4] == [
        "CPU: C2-03CPU",
        "slot 0: empty (C2-FILL)",
        "expansion 1: C0-04AD (4 analog inputs)",
    ]
    assert lines[4].startswith("Could not read the channel assignments: ")
    assert lines[4].endswith("These lines give counts, not addresses.")


def test_hardware_says_when_project_ini_names_no_cpu(tmp_path: Path) -> None:
    assert _hardware(tmp_path, "[SystemConfig]\n") == "PLC name: (none)\nCPU: none in Project.ini"


def test_hardware_needs_a_connected_click_window() -> None:
    with pytest.raises(ValueError, match="No CLICK window is connected"):
        dispatch(DispatchContext(), "hardware")


def test_hardware_says_what_to_do_when_project_ini_cannot_be_read(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Save the project in CLICK, then run hardware again"):
        _hardware(tmp_path, None)


class _Status(Enum):
    BUILDING = "building"
    READY = "ready"
    FAILED = "failed"


class _Analysis:
    def __init__(self, status: _Status, *, available: bool = False) -> None:
        self.status = status
        self.is_available = available
        self.project_dir = None


class _Store:
    loaded_row_count = 2
    is_database = True
    user_overrides: dict[int, object] = {}

    def get_dirty_keys(self) -> set[int]:
        return set(self.user_overrides)


def test_workflow_footer_composes_outgoing_changes_before_capability() -> None:
    store = _Store()
    store.user_overrides = {1: object(), 2: object()}
    ctx = DispatchContext(
        store=store,
        analysis=_Analysis(_Status.READY, available=True),
        synced_pending=7,
        staged_rungs=31,
    )

    assert _status_footer(ctx) == (
        "\n[2 tags staged | 7 tags synced | 31 rungs staged | "
        "Next: Sync tags in ClickNick, paste rungs if needed, then Save in CLICK]"
        "\n[workspace ready | use Tools > Simulate to start a simulation for pyrung live]"
    )


def test_workflow_footer_uses_singular_nouns() -> None:
    store = _Store()
    store.user_overrides = {1: object()}

    assert _status_footer(DispatchContext(store=store)) == (
        "\n[1 tag staged | Next: Sync in ClickNick]"
    )
    assert _status_footer(DispatchContext(store=_Store(), synced_pending=1)) == (
        "\n[1 tag synced | Next: Save in CLICK]"
    )
    assert _status_footer(DispatchContext(store=_Store(), staged_rungs=1)) == (
        "\n[1 rung staged | Next: Paste if needed, then Save in CLICK]"
    )


def test_ping_reports_loaded_source_rows() -> None:
    result = dispatch(DispatchContext(store=_Store()), "ping")

    assert "addresses loaded: 2" in result


def test_ping_reports_unsaved_project_capability() -> None:
    ctx = DispatchContext(project_saved=False)

    assert dispatch(ctx, "ping").endswith(
        "status: project not saved in CLICK | Save in CLICK to build the workspace"
    )


def test_ping_reports_pyrung_live_when_project_is_ready() -> None:
    ctx = DispatchContext(
        analysis=_Analysis(_Status.READY, available=True),
        project_saved=True,
        pyrung_live_available=True,
    )

    assert dispatch(ctx, "ping").endswith("status: simulation ready for pyrung live")


def test_ping_prompts_for_console_when_project_is_ready_but_dap_is_closed() -> None:
    ctx = DispatchContext(
        analysis=_Analysis(_Status.READY, available=True),
        project_saved=True,
    )

    assert dispatch(ctx, "ping").endswith(
        "status: workspace ready | use Tools > Simulate to start a simulation for pyrung live"
    )


def test_ping_reports_project_preparing_during_analysis() -> None:
    ctx = DispatchContext(
        analysis=_Analysis(_Status.BUILDING),
        project_saved=True,
    )

    assert dispatch(ctx, "ping").endswith("status: building the workspace")


def test_ping_reports_project_unavailable_after_analysis_failure() -> None:
    ctx = DispatchContext(
        analysis=_Analysis(_Status.FAILED),
        project_saved=True,
    )

    assert dispatch(ctx, "ping").endswith("status: could not build the workspace")


def test_ping_gives_the_reason_the_workspace_build_failed() -> None:
    analysis = _Analysis(_Status.FAILED)
    analysis.error = "main.py: rung 3 has no output"
    ctx = DispatchContext(analysis=analysis, project_saved=True)

    assert dispatch(ctx, "ping").endswith(
        "status: could not build the workspace: main.py: rung 3 has no output"
    )


def test_failed_analysis_exposes_workspace_and_source_listing(tmp_path) -> None:
    source = tmp_path / "src" / "plc"
    source.mkdir(parents=True)
    (source / "main.py").write_text("with rung():\n    time_drum(...).reset()\n", encoding="utf-8")
    analysis = _Analysis(_Status.FAILED)
    analysis.project_dir = tmp_path
    ctx = DispatchContext(store=_Store(), analysis=analysis, project_saved=True)

    result = dispatch(ctx, "ping")
    assert f"workspace: {tmp_path}" in result
    assert "could not build the workspace | the last workspace built is still there" in result
    assert "main" in dispatch(ctx, "rung list")
