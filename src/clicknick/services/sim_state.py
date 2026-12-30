"""Store what the simulator remembers between sessions.

It remembers switch positions, Momentary/Maintained choices, analog values, forces, bench
links, whether the RUN hint has been seen, and in a durable workspace the PLC data file
that was loaded last. Before a durable workspace is paired, the file is
``%LOCALAPPDATA%\\ClickNick\\simulator\\<PLC name>.toml``. Once a workspace is
paired, the file moves to ``<workspace>/simulator.toml`` so it travels with the
engineering work.
"""

from __future__ import annotations

import math
import os
import re
import tempfile
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

import tomlkit
from pyclickplc.addresses import normalize_address, parse_address
from pyrung.click import MIGRATIONS

from .physical_response import PHYSICAL_KEYS, Response, response_check, response_of
from .project_workspace import check_workspace_exists

PlcValue = bool | int | float | str

STATE_FILENAME = "simulator.toml"
DEFAULT_MODBUS_PORT = 502
_VERSION = 1


@dataclass(frozen=True)
class BenchLink:
    """A change to the feedback wiring on one input that the program does not declare.

    *enable* is the CLICK address that drives the feedback, with an optional *trigger*
    value. ``None`` cuts the program's own link on that input. *response* holds pyrung's
    response keys as a comment writes them (``response(on_delay="2s")``). A disabled entry
    is kept but not applied.
    """

    enable: str | None
    trigger: int | str | None = None
    response: Response = ()
    enabled: bool = True

    @property
    def cut(self) -> bool:
        return self.enable is None


@dataclass(frozen=True)
class SimulatorState:
    """The simulator's remembered settings. Keys are CLICK display addresses."""

    switches: Mapping[str, bool] = field(default_factory=dict)
    momentary: frozenset[str] = frozenset()
    analog: Mapping[str, float] = field(default_factory=dict)
    forces: Mapping[str, PlcValue] = field(default_factory=dict)
    #: Bench links by feedback address, and whether they are applied at all.
    links: Mapping[str, BenchLink] = field(default_factory=dict)
    #: Links the file holds but ClickNick can't read, with the reason. They are not saved back.
    unread_links: tuple[tuple[str, str], ...] = ()
    #: Forces the file holds on something that is not a CLICK address. Not saved back.
    unread_forces: tuple[str, ...] = ()
    bench_wiring: bool = True
    run_hint_seen: bool = False
    modbus_port: int = DEFAULT_MODBUS_PORT
    modules: tuple[str, ...] = ()
    #: The PLC data file that was loaded last, as :func:`plc_data_entry` writes it.
    plc_data: str | None = None
    #: The modified time of that file when the simulator last read it, in seconds.
    plc_data_mtime: float | None = None


@dataclass(frozen=True)
class RestoreResult:
    """A state trimmed to the hardware and addresses that still exist."""

    state: SimulatorState
    dropped: tuple[str, ...] = ()
    hardware_changed: bool = False


def app_data_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    root = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return root / "ClickNick" / "simulator"


def _safe_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned or "unnamed"


def app_data_state_path(plc_name: str, *, root: Path | None = None) -> Path:
    return (root or app_data_dir()) / f"{_safe_name(plc_name)}.toml"


def workspace_state_path(workspace_dir: Path) -> Path:
    return workspace_dir / STATE_FILENAME


def plc_data_entry(path: Path, workspace_dir: Path) -> str:
    """Return how the state file names the PLC data file at *path*.

    A file in *workspace_dir* or below it is named relative to the workspace, with forward
    slashes, so the name still holds after the folder moves. Any other file is named by its
    absolute path.
    """
    try:
        return path.resolve().relative_to(workspace_dir.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def plc_data_path(entry: str, workspace_dir: Path) -> Path:
    """Return the PLC data file that *entry* names, as :func:`plc_data_entry` wrote it."""
    return workspace_dir / Path(entry)


def can_force(address: str) -> bool:
    """Return False if *address* is a system point (SC or SD), and True otherwise.

    The PLC writes a system point every scan, so pyrung refuses a force on one. A patch
    writes a system point where CLICK allows a write.
    """
    normalized = normalize_address(address)
    return normalized is None or parse_address(normalized)[0] not in ("SC", "SD")


def waiting_force_text(address: str) -> str:
    """Return why the force on *address* waits, for the tooltips that mark a waiting force."""
    return (
        f"Force waiting. No rung in the simulation uses {address} yet, so the force holds "
        "nothing. It applies once the simulation runs a program with a rung that uses "
        f"{address}."
    )


def waiting_link_text(feedback: str, link: BenchLink, end: str) -> str:
    """Return why the bench link or cut on *feedback* waits, for the marks of a waiting link.

    *end* is pyrung's word for the end that no rung uses: ``feedback``, ``enable`` or
    ``both``. A cut has only its feedback. pyrung applies a waiting cut only in a program
    that links its feedback, and drops it as ``unlinked`` in any other.
    """
    if link.cut:
        return (
            f"Cut waiting. No rung in the simulation uses {feedback} yet, so the cut does "
            f"nothing. It applies once the simulation runs a program that links {feedback}."
        )
    if end == "both":
        unused = f"{feedback} or {link.enable}"
        needed = f"rungs that use {feedback} and {link.enable}"
    else:
        unused = link.enable if end == "enable" else feedback
        needed = f"a rung that uses {unused}"
    return (
        f"Link waiting. No rung in the simulation uses {unused} yet, so the bench link does "
        f"nothing. It applies once the simulation runs a program with {needed}."
    )


def _address(value: object) -> str | None:
    return normalize_address(value) if isinstance(value, str) else None


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _key_text(value: object) -> str | None:
    """Return a response value as text.

    A hand-written file may give a number (``ramp_on = 0.8``).
    """
    if isinstance(value, int | float) and not isinstance(value, bool):
        return str(value)
    return _text(value)


def _old_profile(value: object) -> Response:
    """Return the response that an older bench file's ``profile`` token held, rewritten by pyrung.

    Every migration runs in order over the tokens, as ``upgrade_comment`` runs them over a
    comment. Raise ValueError if an old token is left.
    """
    text = _text(value)
    if text is None:
        return ()
    tokens = [f"profile={text}"]
    for migration in MIGRATIONS:
        upgraded: list[str] = []
        for token in tokens:
            rewritten = migration.rewrite_token(token)
            upgraded += [token] if rewritten is None else [t.strip() for t in rewritten.split(",")]
        tokens = upgraded
    if any(token.startswith("profile=") for token in tokens):
        raise ValueError(f"the old setting profile={text} has no upgrade")
    pairs = (token.partition("=") for token in tokens)
    return response_of({name: new.strip() if sep else True for name, sep, new in pairs})


def _parse_link(value: object) -> BenchLink | None:
    """Return the bench link in a file entry, or ``None`` if the entry has no link at all.

    Raise ValueError for a link whose response pyrung can't read, so the user is told.
    """
    if not isinstance(value, Mapping):
        return None
    enabled = value.get("enabled", True) is not False
    if value.get("cut") is True:
        return BenchLink(None, enabled=enabled)
    raw_enable = value.get("enable")
    if raw_enable is None:
        return None
    enable = _address(raw_enable)
    if enable is None:
        raise ValueError(f"its enable {raw_enable} is not a CLICK address")
    trigger = value.get("trigger")
    found = response_of(
        {
            name: (value.get(name) is True) if key.is_flag else _key_text(value.get(name))
            for name, key in PHYSICAL_KEYS.items()
        }
    )
    if not found:
        found = _old_profile(value.get("profile"))
    if not found:
        raise ValueError("it has no response")
    errors = response_check(found)
    if errors:
        raise ValueError(" ".join(errors))
    return BenchLink(
        enable,
        trigger=trigger
        if isinstance(trigger, int | str) and not isinstance(trigger, bool)
        else None,
        response=found,
        enabled=enabled,
    )


def _parse(data: Mapping[str, object]) -> SimulatorState:
    def table(name: str) -> Mapping[str, object]:
        value = data.get(name, {})
        return value if isinstance(value, Mapping) else {}

    switches = {
        address: value
        for key, value in table("switches").items()
        if isinstance(value, bool) and (address := _address(key))
    }
    momentary = frozenset(
        address
        for key, value in table("input_modes").items()
        if value == "momentary" and (address := _address(key))
    )
    analog = {
        address: float(value)
        for key, value in table("analog").items()
        if isinstance(value, int | float)
        and not isinstance(value, bool)
        and (address := _address(key))
    }
    forces: dict[str, PlcValue] = {}
    unread_forces: list[str] = []
    for key, value in table("forces").items():
        if not isinstance(value, bool | int | float | str):
            continue
        address = _address(key)
        if address is None:
            unread_forces.append(key)
        else:
            forces[address] = value
    links: dict[str, BenchLink] = {}
    unread_links: list[tuple[str, str]] = []
    for key, value in table("links").items():
        address = _address(key)
        if address is None:
            unread_links.append((key, "it is not a CLICK address"))
            continue
        try:
            link = _parse_link(value)
        except ValueError as exc:
            unread_links.append((address, str(exc)))
            continue
        if link is not None:
            links[address] = link
    port = data.get("modbus_port", DEFAULT_MODBUS_PORT)
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        port = DEFAULT_MODBUS_PORT
    modules = data.get("modules", ())
    plc_data = data.get("plc_data")
    plc_data_mtime = data.get("plc_data_mtime")
    return SimulatorState(
        switches=switches,
        momentary=momentary,
        analog=analog,
        forces=forces,
        links=links,
        unread_links=tuple(unread_links),
        unread_forces=tuple(unread_forces),
        bench_wiring=data.get("bench_wiring") is not False,
        run_hint_seen=data.get("run_hint_seen") is True,
        modbus_port=port,
        modules=tuple(m for m in modules if isinstance(m, str))
        if isinstance(modules, list)
        else (),
        plc_data=_text(plc_data),
        plc_data_mtime=float(plc_data_mtime)
        if isinstance(plc_data_mtime, int | float) and not isinstance(plc_data_mtime, bool)
        else None,
    )


def load_state(path: Path) -> SimulatorState:
    """Read a state file. A missing file is an empty state.

    Raises ValueError for a file that is not valid TOML and OSError if it
    cannot be read. Unknown or malformed entries are skipped.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return SimulatorState()
    try:
        return _parse(tomllib.loads(text))
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{path} is not valid TOML: {exc}") from exc


def _sorted_items(values: Mapping[str, object]) -> list[tuple[str, object]]:
    from .sim_hardware import address_sort_key

    return sorted(values.items(), key=lambda item: address_sort_key(item[0]))


def dump_state(state: SimulatorState) -> str:
    doc = tomlkit.document()
    doc.add(tomlkit.comment("ClickNick simulator state. Safe to delete."))
    doc["version"] = _VERSION
    doc["run_hint_seen"] = state.run_hint_seen
    doc["modbus_port"] = state.modbus_port
    doc["modules"] = list(state.modules)
    if state.plc_data is not None:
        doc["plc_data"] = state.plc_data
    if state.plc_data_mtime is not None:
        doc["plc_data_mtime"] = state.plc_data_mtime
    for name, values in (
        ("switches", state.switches),
        ("input_modes", {address: "momentary" for address in state.momentary}),
        ("analog", state.analog),
        ("forces", state.forces),
    ):
        section = tomlkit.table()
        for key, value in _sorted_items(values):
            section[key] = value
        doc[name] = section
    doc["bench_wiring"] = state.bench_wiring
    links = tomlkit.table()
    for address, link in _sorted_items(state.links):
        assert isinstance(link, BenchLink)
        entry = tomlkit.inline_table()
        if link.cut:
            entry["cut"] = True
        else:
            entry["enable"] = link.enable
            if link.trigger is not None:
                entry["trigger"] = link.trigger
            for key, value in link.response:
                entry[key] = value
        if not link.enabled:
            entry["enabled"] = False
        links[address] = entry
    doc["links"] = links
    return tomlkit.dumps(doc)


def save_state(path: Path, state: SimulatorState, *, workspace: Path | None = None) -> None:
    """Write *state* atomically.

    *workspace* is the paired workspace that holds *path*, or None for a file in
    ``%LOCALAPPDATA%``. The function never makes a workspace folder. It raises
    WorkspaceMissingError if *workspace* has no ``.clicknick.toml``. Otherwise it makes the
    folder of *path* if needed.
    """
    if workspace is not None:
        check_workspace_exists(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, staging_value = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    os.close(descriptor)
    staging = Path(staging_value)
    try:
        staging.write_text(dump_state(state), encoding="utf-8")
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


@dataclass(frozen=True)
class StateFile:
    """Where the state lives now, and anything the user should be told about the move.

    *held_settings* is True if a file was already at *path*, so its settings are the ones to use.
    """

    path: Path
    notice: str | None = None
    held_settings: bool = False


def settle_state_file(
    plc_name: str, workspace_dir: Path | None, *, app_data_root: Path | None = None
) -> StateFile:
    """Pick the state file, moving the app-data copy into a newly paired workspace.

    If the workspace already has its own ``simulator.toml``, that copy wins and the
    app-data copy is deleted. The function never makes the workspace folder. Before it moves
    the app-data copy, it raises WorkspaceMissingError if *workspace_dir* has no
    ``.clicknick.toml``. The app-data copy then stays where it is.
    """
    app_path = app_data_state_path(plc_name, root=app_data_root)
    if workspace_dir is None:
        return StateFile(app_path, held_settings=app_path.is_file())

    target = workspace_state_path(workspace_dir)
    if not app_path.is_file():
        return StateFile(target, held_settings=target.is_file())
    if target.is_file():
        app_path.unlink(missing_ok=True)
        return StateFile(
            target,
            "This workspace already had simulator settings, so ClickNick is using "
            "them instead of the ones saved before the workspace was set up.",
            held_settings=True,
        )
    check_workspace_exists(workspace_dir)
    try:
        app_path.replace(target)
    except OSError:
        # A file cannot be renamed across drives, so copy it and delete the original.
        target.write_bytes(app_path.read_bytes())
        app_path.unlink(missing_ok=True)
    return StateFile(target)


def adopt_snapshot(
    state: SimulatorState,
    snapshot: Mapping[str, PlcValue],
    *,
    inputs: Iterable[str],
    analog_inputs: Iterable[str],
) -> SimulatorState:
    """Set switches and analog inputs to the values in a PLC data dump (the snapshot wins).

    Momentary inputs keep no position, so they are left alone. Forces are left alone too.
    If CLICK cannot show an analog value (a DF cell it writes as ``Err-Format``, read as
    NaN), that input stays as it was.
    """
    switches = dict(state.switches)
    for address in inputs:
        if address in state.momentary or address not in snapshot:
            continue
        if snapshot[address]:
            switches[address] = True
        else:
            switches.pop(address, None)
    analog = dict(state.analog)
    for address in analog_inputs:
        value = snapshot.get(address)
        if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
            analog[address] = float(value)
    return replace(state, switches=switches, analog=analog)


def restore_state(
    state: SimulatorState,
    *,
    analog_inputs: Iterable[str],
    modules: tuple[str, ...],
) -> RestoreResult:
    """Keep only the analog values whose DF the current hardware assigns to an analog input.

    A switch stays, even on an X address that no module provides. Forces and bench links may
    target any CLICK address, so they are kept as long as the address is valid. The module list
    is updated to *modules*.
    """
    analog_set = set(analog_inputs)
    dropped: list[str] = []

    def keep(address: str, allowed: set[str]) -> bool:
        if address in allowed:
            return True
        dropped.append(address)
        return False

    analog = {a: v for a, v in state.analog.items() if keep(a, analog_set)}
    forces = {a: v for a, v in state.forces.items() if normalize_address(a) == a}
    dropped.extend(a for a in state.forces if a not in forces)
    links = {a: link for a, link in state.links.items() if normalize_address(a) == a}
    dropped.extend(a for a in state.links if a not in links)
    hardware_changed = bool(state.modules) and tuple(state.modules) != tuple(modules)
    trimmed = replace(
        state,
        analog=analog,
        forces=forces,
        links=links,
        modules=tuple(modules),
    )
    return RestoreResult(trimmed, tuple(dict.fromkeys(dropped)), hardware_changed=hardware_changed)
