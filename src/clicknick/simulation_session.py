"""Simulation session: one simulated PLC for the connected CLICK project.

A ConnectionSession owns the session. The session has no tkinter code. It owns the pyrung
DAP subprocess, which starts with a Modbus server, real-time pacing and STOP mode. It also
owns the Modbus client that polls the values the Simulator window shows, the switch, analog
and force settings and the bench links that the user chose, and the saving of those choices.
The Simulator window (with its console) and the Dataview editor observe the session and call
its methods. Neither of them owns the simulation.

Two channels reach the simulated PLC. The session reads values over Modbus, exactly as from
real hardware. Inputs (switches, analog values), mode, speed, stepping, forces, bench links
and program writes go to pyrung as console lines over DAP (``DapService.console``). Each
panel action echoes the line that it sent. pyclickplc's Modbus client refuses an X write.
The Simulator's Modbus server accepts one, as a CLICK does, so a client outside ClickNick can
change an input.

Every public method runs on the UI thread, except :meth:`post_to_ui`. Work that blocks runs on worker threads. A worker
thread never calls Tk. It posts its result to the session's ``UiInbox``, and a pump on the UI
thread runs it (:meth:`SimulationSession._post`).
"""

from __future__ import annotations

import enum
import json
import os
import queue
import threading
import traceback
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pyclickplc.addresses import (
    format_address_display,
    get_addr_key,
    normalize_address,
    parse_addr_key,
    parse_address,
)

from .services.link_annotation import link_text, linked_feedbacks
from .services.physical_response import (
    Response,
    response_from_dap,
    response_kind,
    response_label,
    response_tokens,
)
from .services.program_carry import CarryPlan, address_of, plan_carry
from .services.project_workspace import SIDECAR_NAME
from .services.recordings import free_recording_path
from .services.sim_hardware import (
    MODULE_STATUS_PREFIX,
    PanelLayout,
    build_panel_layout,
    io_addresses,
    layout_error_text,
    unknown_layout_text,
)
from .services.sim_state import (
    BenchLink,
    RestoreResult,
    SimulatorState,
    adopt_snapshot,
    app_data_dir,
    load_state,
    plc_data_entry,
    plc_data_path,
    restore_state,
    save_state,
    settle_state_file,
    workspace_state_path,
)
from .services.tag_names import is_clock_tag, name_word, system_tag_addresses, system_tag_keys
from .utils.scheduling import UiInbox

if TYPE_CHECKING:
    from .services.analysis_service import AnalysisService, ProgramStop
    from .services.dap_service import DapService, ForceListing
    from .services.project_workspace import PlcSourceWatch
    from .services.why_rungs import Ladder, WhyAnswer

PlcValue = bool | int | float | str

MODBUS_HOST = "127.0.0.1"
#: Simulation speed choices: multiples of wall time; 0 = as fast as possible.
SPEEDS: tuple[float, ...] = (0.5, 1.0, 2.0, 10.0, 0.0)
#: The name that pyrung gives a recording that the Simulator's Record button starts.
RECORDING_NAME = "recording"
#: Seconds to wait for pyrung to save a recording before the simulation stops.
RECORDING_SAVE_TIMEOUT = 5.0
#: Seconds that a launch, or the app's exit, waits for the simulation that stopped last to
#: save its recording and end. The action worker first sends the lines that it holds, and a
#: line waits up to 10 s. Then the save waits up to RECORDING_SAVE_TIMEOUT. After this time,
#: the launch ends the old process itself, which can take 3 s more.
STOP_WAIT_S = 16.0

ANALYSIS_POLL_MS = 500
#: Give a large program room to convert, but never poll forever.
ANALYSIS_TIMEOUT_MS = 120_000
WATCH_MS = 2000
#: How long an analog value must hold still before its console echo shows.
ECHO_SETTLE_MS = 500
MODBUS_INFO_MS = 1000
SAVE_DELAY_MS = 500
MODBUS_POLL_S = 0.1
#: How often the UI thread runs the callbacks that worker threads posted (``UiInbox``)
POST_PUMP_MS = 15
#: A refusal to run lists this many rungs ClickNick cannot read and counts the rest.
UNREADABLE_LISTED = 10
#: The PLC data notice lists this many ranges of Text addresses and counts the rest.
PLC_DATA_LISTED = 10


SwitchPosition = Literal["stop", "step", "run"]
#: Labels for the CPU mode switch. The middle position's name is not final;
#: rename it here only.
STEP_LABEL = "STEP"
SWITCH_LABELS: dict[SwitchPosition, str] = {"stop": "STOP", "step": STEP_LABEL, "run": "RUN"}

#: Labels for a frame's ``source.origin``. When the origin is listed here, the UI says who
#: moved the mode switch. ``dap`` is ClickNick itself, and ``worker`` is the scan loop
#: reporting its own pause, so neither is listed. Modbus writes never change the mode.
_ORIGIN_LABELS = {"live": "Console"}


def format_speed(speed: float) -> str:
    """``0`` -> ``"Max"``; ``0.5`` -> ``"0.5x"``; ``2.0`` -> ``"2x"``."""
    if speed <= 0:
        return "Max"
    return f"{speed:.2f}".rstrip("0").rstrip(".") + "x"


class Scheduler(Protocol):
    """What the session needs from the UI toolkit (a Tk root satisfies it)."""

    def after(self, ms: int, func: Callable[[], object]) -> Any: ...

    def after_cancel(self, id: Any) -> None: ...


class SimStatus(enum.Enum):
    IDLE = "idle"  # nobody is using the simulator
    WAITING = "waiting"  # waiting for program analysis
    STARTING = "starting"
    READY = "ready"
    FAILED = "failed"


EventKind = Literal["status", "frame", "values", "modbus", "desired", "layout", "message", "echo"]
MessageLevel = Literal["output", "progress", "error"]


@dataclass(frozen=True)
class SimEvent:
    """A change that listeners may want to show.

    ``kind`` is one of these:

    - ``status``: the session's lifecycle changed.
    - ``frame``: the mode, scan, forces or pending writes changed.
    - ``values``: new Modbus values arrived.
    - ``modbus``: the server info changed.
    - ``desired``: the switch, analog or force settings changed.
    - ``layout``: the hardware layout changed.
    - ``message``: a line for the transcript, in ``text`` and ``level``.
    - ``echo``: the console command (in ``text``) that does what the user just did on the panel.
    """

    kind: EventKind
    text: str = ""
    level: MessageLevel = "output"


ChangeCause = Literal["save", "rebuilt", "source", "unconverted"]
#: How a changed program reaches the simulation, the same as when you write to a CLICK.
#: In RUN it is ``run_time_edit`` or ``stop_and_write``. Otherwise it is ``write``. After a
#: write fails, ``restart`` is offered as well. It starts a new process.
ProgramAction = Literal["run_time_edit", "stop_and_write", "write", "restart"]


@dataclass(frozen=True)
class ProgramChange:
    """A program that the simulation does not run: CLICK saved one, or the workspace source changed.

    Nothing reaches the simulation until the user writes the program (see *actions*). If CLICK
    saved a program that could not be converted, there is nothing to write.
    """

    cause: ChangeCause
    text: str
    actions: tuple[ProgramAction, ...] = ()


LinkSource = Literal["project", "bench"]


@dataclass(frozen=True)
class WiredLink:
    """One feedback link, either from the program (``project``) or a bench change.

    Addresses are CLICK display addresses. A bench change that cuts a link has no enable.
    ``active`` is True while the simulation runs the link. A project link is not active while
    a bench change replaces or cuts it.
    """

    feedback: str
    enable: str | None
    source: LinkSource
    trigger: int | str | None = None
    response: Response = ()
    active: bool = False
    pending: bool = False
    enabled: bool = True
    #: True for a bench link or cut that pyrung keeps waiting, because no rung in the
    #: simulation uses its feedback or its enable (:attr:`SimulationSession.waiting_links`).
    waiting: bool = False

    @property
    def cut(self) -> bool:
        return self.enable is None

    @property
    def response_label(self) -> str:
        """Return the response as label text, such as ``on_delay=2s, off_delay=500ms``."""
        return response_label(self.response)

    @property
    def kind(self) -> str:
        """Return the response's kind (``delay``, ``ramp``...), or ``""`` if it has none."""
        kind = response_kind(self.response)
        return "" if kind is None else kind.name


def _error_text(exc: Exception) -> str:
    """Return *exc* as text that names its type, such as ``KeyError: 'value'``."""
    text = str(exc)
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


class _SerialWorker:
    """Runs submitted jobs one at a time, in order, on one daemon thread.

    If a job raises, the worker prints the traceback, passes the exception to *on_error* and
    runs the next job.
    """

    def __init__(self, name: str, on_error: Callable[[Exception], None] | None = None) -> None:
        self._name = name
        self._on_error = on_error
        self._queue: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None

    def _loop(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            try:
                job()
            except Exception as exc:
                traceback.print_exc()
                if self._on_error is not None:
                    self._on_error(exc)

    def submit(self, job: Callable[[], None]) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name=self._name)
            self._thread.start()
        self._queue.put(job)

    def close(self) -> None:
        if self._thread is not None:
            self._queue.put(None)
            self._thread = None


def _start_thread(target: Callable[[], None], name: str) -> None:
    threading.Thread(target=target, daemon=True, name=name).start()


def _default_stops_reader(project_dir: Path) -> tuple[ProgramStop, ...]:
    from .services.program_stops import read_program_stops

    return read_program_stops(project_dir)


@dataclass(frozen=True)
class _StopsReading:
    """Where the program in ``src/plc`` stops, as one read of the source found it."""

    rungs: tuple[ProgramStop, ...]
    #: A snapshot of ``src/plc`` taken just before the read, or None if the read failed or the
    #: snapshot could not be taken
    source: PlcSourceWatch | None
    #: Why the read failed, or None if it succeeded
    error: str | None = None


class _StopsRead:
    """Read where the program in *project_dir* stops, on a thread of its own.

    A launch or a write starts it beside pyrung's load of the same source, so the read adds
    no wait of its own unless it takes longer than the load. If *earlier* is the last read
    that succeeded and ``src/plc`` still matches its snapshot, this does not read again. It
    returns *earlier* instead.
    """

    def __init__(
        self,
        reader: Callable[[Path], tuple[ProgramStop, ...]],
        project_dir: Path,
        earlier: _StopsReading | None = None,
    ) -> None:
        self._reading = _StopsReading((), None)
        self._thread = threading.Thread(
            target=self._run, args=(reader, project_dir, earlier), daemon=True, name="sim-stops"
        )
        self._thread.start()

    def _run(
        self,
        reader: Callable[[Path], tuple[ProgramStop, ...]],
        project_dir: Path,
        earlier: _StopsReading | None,
    ) -> None:
        if earlier is not None and earlier.source is not None and earlier.source.same():
            self._reading = earlier
            return
        # Take the snapshot first. An edit made during the read then counts as a change.
        source = _watch_source(project_dir)
        try:
            self._reading = _StopsReading(tuple(reader(project_dir)), source)
        except Exception as exc:
            self._reading = _StopsReading((), None, str(exc) or type(exc).__name__)

    def result(self) -> _StopsReading:
        """Wait for the read and return what it found."""
        self._thread.join()
        return self._reading


def _default_dap_factory(**callbacks: Any) -> DapService:
    from .services.dap_service import DapService

    return DapService(**callbacks)


def _default_modbus_factory(**kwargs: Any) -> Any:
    from pyclickplc import ModbusService, ReconnectConfig

    return ModbusService(reconnect=ReconnectConfig(delay_s=0.5, max_delay_s=2.0), **kwargs)


def _default_layout_reader(project_ini: Path, used_io: Iterable[str]) -> PanelLayout:
    from .services.sim_hardware import read_panel_layout

    return read_panel_layout(project_ini, used_io)


def _default_snapshot_reader(path: Path) -> Mapping[str, PlcValue]:
    from pyclickplc import read_plc_data

    return read_plc_data(path)


def _command_value(value: PlcValue) -> str:
    """Return *value* as you type it in the console, so that pyrung reads the same value back.

    A bool is ``true`` or ``false``. A float takes its short form, such as ``2`` or ``0.5``,
    when that form reads back as the same number, and its full form otherwise. pyrung reads
    ``2`` as an integer and stores it in a REAL tag as 2.0. Text goes in quotes, as pyrung's
    console writes it, so that ``"5"`` stays text.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        short = f"{value:g}"
        return short if float(short) == value else repr(value)
    if isinstance(value, int):
        return str(value)
    quote = "'" if '"' in value else '"'
    return f"{quote}{value}{quote}"


def _patch_line(values: Mapping[str, PlcValue]) -> str:
    """Return the console line that patches *values*, keyed by tag name or CLICK address."""
    pairs = (f"{name_word(target)} {_command_value(value)}" for target, value in values.items())
    return " ".join(["patch", *pairs])


def _mode_line(mode: Literal["run", "stop"], patches: Mapping[str, PlcValue] | None = None) -> str:
    """Return the console line that enters *mode* and patches *patches* before the first scan."""
    if not patches:
        return f"mode {mode}"
    return f"mode {mode} {json.dumps({'patches': dict(patches)}, ensure_ascii=False)}"


def _reload_line(plan: Mapping[str, Any]) -> str:
    """Return the console line that writes the program with *plan* (``CarryPlan.as_dap()``).

    pyrung reads a table that the line leaves out as an empty one. So the line names only the
    tables that hold an entry, and ``reload {}`` is a reload with nothing to place.
    """
    tables = {key: table for key, table in plan.items() if table}
    return f"reload {json.dumps(tables, ensure_ascii=False)}"


def _link_line(feedback: str, enable: str | None, link: BenchLink) -> str:
    """Return the console line that makes *link* on *feedback*, driven by *enable*.

    *feedback* and *enable* are tag names or CLICK addresses. The console splits a line at
    spaces. pyrung reads ``2 s`` and ``2s`` as the same time, so each response value loses
    its spaces. An enable in quotes keeps its ``~`` before the quotes and its trigger after
    them, as in ``~"Motor Run"`` and ``"Motor Run":2``.
    """
    if link.cut or enable is None:
        return f"unlink {name_word(feedback)}"
    keys = ["".join(token.split()) for token in response_tokens(link.response)]
    return " ".join(["link", name_word(feedback), link_text(name_word(enable), link), *keys])


def _unavailable(exc: BaseException) -> bool:
    """Return True if the simulation never answered because it stopped, died or hung.

    Return False for any other error, such as a refusal.
    """
    from .services.dap_service import DapUnavailableError

    return isinstance(exc, DapUnavailableError)


#: pyrung's codes for a patch that it refused because no rung reaches any of its points.
#: pyrung gives ``unknown`` when it knows none of the points, as in a program with no TagMap.
_REACHED_NONE = frozenset({"unreached", "unknown"})


def _reached_none(exc: BaseException) -> bool:
    """Return True if pyrung refused a patch only because no rung reaches any point in it."""
    from .services.dap_service import DapRequestError

    return isinstance(exc, DapRequestError) and exc.code in _REACHED_NONE


def _patch_inputs(dap: Any, patches: Mapping[str, PlcValue]) -> None:
    """Patch *patches* into the simulation, keyed by tag name or CLICK address.

    pyrung patches the points that a rung reaches and skips the rest. It refuses the patch
    when no rung reaches any of its points. That refusal is not an error here. The caller
    keeps every value, and the next patch sends the skipped ones again. When *patches* is
    empty, this sends nothing.
    """
    if not patches:
        return
    try:
        dap.console(_patch_line(patches))
    except Exception as exc:
        if not _reached_none(exc):
            raise


def _enter_run(
    dap: Any, patches: Mapping[str, PlcValue], echo: Callable[[str], object] | None = None
) -> None:
    """Switch the simulation to RUN with *patches*.

    pyrung skips each point that no rung reaches. If no rung reaches any of them, it refuses
    the whole line, and this sends a plain ``mode run`` instead. *echo*, if given, receives
    each line just before it is sent.
    """
    line = _mode_line("run", patches)
    if echo is not None:
        echo(line)
    try:
        dap.console(line)
    except Exception as exc:
        if not patches or not _reached_none(exc):
            raise
    else:
        return
    line = _mode_line("run")
    if echo is not None:
        echo(line)
    dap.console(line)


def _force_line(target: str, value: PlcValue) -> str:
    """Return the console line that forces *target* (a tag name or CLICK address) to *value*."""
    return f"force {name_word(target)} {_command_value(value)}"


def _continue(dap: Any) -> None:
    """Start continuous scanning.

    Nothing waits for pyrung's answer. pyrung refuses ``continue`` only when it already
    runs, and the user should see nothing then.
    """
    dap.console("continue", wait=False)


def _send_link(dap: Any, feedback: str, link: BenchLink) -> None:
    """Send one bench link to the simulation by address, either a cut or a link with its response."""
    dap.console(_link_line(feedback, link.enable, link))


def _watch_source(project_dir: Path) -> PlcSourceWatch | None:
    """Return a snapshot of ``src/plc`` in *project_dir*, to tell later if it changed."""
    from .services.project_workspace import PlcSourceWatch

    try:
        return PlcSourceWatch(project_dir)
    except OSError:
        return None


def _link_enable(row: Mapping[str, Any]) -> str | None:
    """Return the enable tag of a bench row in pyrung's link listing, or None for a cut."""
    enable = row.get("enable")
    return None if row.get("cut") or enable is None else str(enable)


def _bench_link(row: Mapping[str, Any], enable: str | None) -> BenchLink:
    """Return a bench row of pyrung's link listing as the user's link, driven by *enable*."""
    enabled = row.get("enabled", True) is not False
    return BenchLink(enable, row.get("trigger"), response_from_dap(row), enabled)


@dataclass(frozen=True)
class _Listing:
    """The forces and links that pyrung had around a write, keyed by CLICK address."""

    forces: Mapping[str, PlcValue]
    links: Mapping[str, BenchLink]
    bench_wiring: bool
    problems: tuple[str, ...] = ()
    #: Text saying what the write released, renamed or could not keep (``CarryPlan.written``).
    carried: str = ""


@dataclass(frozen=True)
class _WriteTarget:
    """The program that a write loads, with the build it came from and the names it uses."""

    generation: int
    names: tuple[Mapping[str, int], Mapping[int, str]]
    saves: int | None


def _address_ranges(addresses: Iterable[str]) -> str:
    """Return *addresses* as text, with each run of consecutive addresses as one range.

    For example, TXT13 to TXT20 becomes ``TXT13-TXT20``. After :data:`PLC_DATA_LISTED` ranges,
    the text counts the rest.
    """
    runs: list[tuple[str, int, int]] = []
    for address in addresses:
        memory_type, number = parse_address(address)
        if runs and runs[-1][0] == memory_type and runs[-1][2] == number - 1:
            runs[-1] = (memory_type, runs[-1][1], number)
        else:
            runs.append((memory_type, number, number))
    parts = [
        format_address_display(memory_type, first)
        if first == last
        else f"{format_address_display(memory_type, first)}-"
        f"{format_address_display(memory_type, last)}"
        for memory_type, first, last in runs
    ]
    text = ", ".join(parts[:PLC_DATA_LISTED])
    if len(parts) > PLC_DATA_LISTED:
        text += f" and {len(parts) - PLC_DATA_LISTED} more"
    return text


def _mtime(path: Path | None) -> float | None:
    if path is None:
        return None
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def _file_bytes(path: Path) -> bytes | None:
    """Return what *path* holds, None if there is no file, or no bytes if it cannot be read."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return b""


class SimulationSession:
    """One simulated PLC, shared by the Simulator, its console and the Dataview."""

    def __init__(
        self,
        *,
        scheduler: Scheduler,
        get_analysis: Callable[[], AnalysisService | None],
        get_project_ini: Callable[[], Path | None],
        session_name: str,
        on_retry_analysis: Callable[[], None] | None = None,
        dap_factory: Callable[..., Any] = _default_dap_factory,
        modbus_factory: Callable[..., Any] = _default_modbus_factory,
        layout_reader: Callable[[Path, Iterable[str]], PanelLayout] = _default_layout_reader,
        snapshot_reader: Callable[[Path], Mapping[str, PlcValue]] = _default_snapshot_reader,
        stops_reader: Callable[[Path], tuple[ProgramStop, ...]] = _default_stops_reader,
        run_background: Callable[[Callable[[], None], str], None] = _start_thread,
        run_serial: Callable[[Callable[[], None]], None] | None = None,
        app_data_root: Path | None = None,
        get_save_count: Callable[[], int] | None = None,
        get_workspace_dir: Callable[[], Path | None] = lambda: None,
        get_plc_name: Callable[[], str | None] = lambda: None,
    ) -> None:
        # How many times CLICK saved, to tell a save from a rebuild (Reload from CLICK, a Sync).
        self._get_save_count = get_save_count
        self._scheduler = scheduler
        # Worker threads post their results here, and the UI thread runs them (_post).
        self._inbox = UiInbox(scheduler, POST_PUMP_MS)
        self._get_analysis = get_analysis
        self._get_project_ini = get_project_ini
        self._get_workspace_dir = get_workspace_dir
        self._get_plc_name = get_plc_name
        self._session_name = session_name
        self._on_retry_analysis = on_retry_analysis
        self._dap_factory = dap_factory
        self._modbus_factory = modbus_factory
        self._layout_reader = layout_reader
        self._snapshot_reader = snapshot_reader
        self._stops_reader = stops_reader
        self._run_background = run_background
        self._worker = _SerialWorker("sim-actions", on_error=self._report_job_error)
        self._run_serial = run_serial or self._worker.submit
        self._app_data_root = app_data_root

        self._listeners: list[Callable[[SimEvent], None]] = []
        # On from turn_on() until turn_off(); windows opening or closing never change it.
        self._enabled = False
        self._closed = False

        # Lifecycle
        self._status = SimStatus.IDLE
        self._error: str | None = None
        self._error_detail: str | None = None
        self._dap: Any | None = None
        self._token = 0
        # The program that the simulation runs. These fields hold the analysis generation it
        # came from, the CLICK save count at that time, its tag names, its folder and what its
        # source held. A launch and a write set them. pyrung never loads files on its own,
        # because autoreload is off.
        self._program_generation = -1
        self._program_saves: int | None = None
        self._program_names: tuple[Mapping[str, int], Mapping[int, str]] | None = None
        # The CLICK rungs that the running program holds as pyrung's undecoded() or as_drawn()
        # marker. The program stops at each one (stop_notice).
        self._program_stops: tuple[ProgramStop, ...] = ()
        # The last read of src/plc that succeeded. A write does not read again while src/plc
        # still matches the snapshot that this read took.
        self._stops_reading: _StopsReading | None = None
        self._program_dir: Path | None = None
        self._program_source: PlcSourceWatch | None = None
        # CLICK's rungs of the program that runs, for the Why popup, and the watch of the
        # source that they were read for (ask_why)
        self._ladder: Ladder | None = None
        self._ladder_program: tuple | None = None
        self._source_changed = False
        # The last finished build that was compared with the program the simulation runs.
        self._examined = -1
        # True while a write (a pyrung reload) waits for its answer. The next field says why the
        # last write failed. The field after it is True when pyrung took the new program but
        # ClickNick could not read where the forces and links went.
        self._writing = False
        self._write_error: str | None = None
        self._write_unread = False
        self._shown_change: ProgramChange | None = None
        # True when a change to the PLC data file or the Modbus port needs a restart that cannot
        # run yet. The restart waits until the write in flight is answered and no build runs.
        # Any launch clears this flag.
        self._restart_due = False
        # The number of Console commands in flight (see run_console_command). No write starts
        # while one runs, because a command could change the forces or links between the
        # write's listing and its reload. The session keeps the count, not the panel, so the
        # count stays right if the user closes the panel that sent a command.
        self._console_commands = 0
        # The name of the recording that runs in pyrung, or None. pyrung's frames do not say
        # whether it records, so the session follows the record lines that the Record button
        # and the Console send. It does not see a recording that `pyrung live` starts.
        self._recording: str | None = None
        # The durable workspace that the recording started in, where it is saved.
        self._recording_dir: Path | None = None
        # Set once the last simulation that stopped has saved its recording and ended. A
        # launch waits for it, because that process holds the Modbus port until it ends.
        self._stopped = threading.Event()
        self._stopped.set()
        self._stopped_dap: Any = None
        # The number of panel lines in flight that run scans (Step with a count, Run for).
        # pyrung answers the requests on its DAP connection in order, so it answers nothing
        # else until such a line ends. The Modbus info is not asked for meanwhile.
        self._scanning = 0
        # The notice that a write or Restart was refused. It stays until one goes through.
        self._refusal: str | None = None
        # The token of a launch whose process died before _on_launched ran for it.
        self._died_token: int | None = None
        self._waited_ms = 0
        self._analysis_after_id: Any | None = None
        self._watch_after_id: Any | None = None
        self._frame_posted = False

        # PLC data snapshot the simulation starts from
        self._plc_data_path: Path | None = None
        self._analog_echo_ids: dict[str, Any] = {}
        # Simulated ms left on each linked input's running delay, by address.
        self._links_pending: dict[str, int] = {}
        self._plc_data_mtime: float | None = None
        # The notice that names the Text addresses pyrung skips in the PLC data file. It shows
        # once the next launch succeeds, because it says how that simulation started.
        self._plc_data_warning: str | None = None
        # The notice that the PLC data file named in the settings is gone, until dismissed
        self._plc_data_missing: str | None = None

        # Modbus
        self._modbus_info: dict[str, Any] = {}
        self._modbus_info_after_id: Any | None = None
        self._modbus: Any | None = None
        self._modbus_connected = False
        self._watched: dict[int, tuple[object, tuple[str, ...]]] = {}
        self._values: dict[str, PlcValue] = {}
        self._values_posted = False
        self._pending_values: Mapping[str, PlcValue] = {}

        # What the user chose, and where it is remembered
        self._state = SimulatorState()
        self._state_path: Path | None = None
        self._save_after_id: Any | None = None
        # True from a change until a save of it succeeds
        self._unsaved = False
        # What the settings file held at the last load or save, or None if there was no file
        self._saved_settings: bytes | None = None
        self._restore_pending = False
        self._restored_forces = 0
        self._notice: str | None = None
        # Counts the changes of the notice, so that an answer that comes late can tell whether
        # a newer notice came first (_show_saved).
        self._notices = 0
        self._pressed: set[str] = set()
        self._speed = 1.0
        self._desired_position: SwitchPosition = "stop"
        # If pyrung never answered a write, the simulation may be left paused. The switch
        # position the user had stays the position that a Restart starts in, until the user
        # moves the switch or a write goes through.
        self._position_held = False
        self._forces_baseline: dict[str, PlcValue] | None = None
        # Each analog input whose write waits in the queue, and how that write names it.
        self._analog_queued: dict[str, str] = {}
        # The links (project and bench) as the simulation reports them. After a launch, the
        # bench links are applied again. Until that has happened, a listing only updates the
        # display and never overwrites what the user chose.
        self._link_rows: tuple[WiredLink, ...] | None = None
        self._links_revision_seen: int | None = None
        self._links_synced = False
        # Read the links again on the next frame, because the simulation did not answer the listing.
        self._links_refetch = False
        # The count of the user's changes to bench links. _on_links copies no listing into the
        # settings if the user changed a link after ClickNick asked for that listing.
        self._links_edits = 0
        self._restored_links = 0

        # Hardware
        self._layout: PanelLayout | None = None
        # The text that the panel shows when ClickNick could not read all of Project.ini, or
        # None. refresh_layout also sets it when Project.ini lists a module that ClickNick does
        # not know. ClickNick does not know the analog inputs of that module, so
        # _restore_when_known trims nothing while it is set.
        self._layout_error: str | None = None
        self._layout_key: tuple[float | None, tuple[int, Any] | None] | None = None
        self._uses_clock = False

    # ------------------------------------------------------------------
    # Listeners and thread hand-off
    # ------------------------------------------------------------------

    def add_listener(self, listener: Callable[[SimEvent], None]) -> None:
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_listener(self, listener: Callable[[SimEvent], None]) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _emit(self, kind: EventKind, text: str = "", level: MessageLevel = "output") -> None:
        event = SimEvent(kind, text, level)
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                traceback.print_exc()

    def _message(self, text: str, level: MessageLevel = "output") -> None:
        self._emit("message", text, level)

    def _echo(self, command: str) -> None:
        """Show the console line that ClickNick sends for what the user just did.

        The action worker posts the echo when it reaches this call, so the Console pane shows
        the lines in the order that pyrung gets them. Call it just before submitting the job
        that sends *command*. A job that decides on the worker which lines to send posts their
        echoes itself, through :meth:`_echo_for`. Nothing shows while the simulation is off,
        because no line goes to it.
        """
        if self._dap is None:
            return
        token = self._token
        self._run_serial(lambda: self._post(partial(self._echo_for, token, command)))

    def _echo_for(self, token: int, command: str) -> None:
        """Echo *command* if the simulation that it went to still runs."""
        if token == self._token and self._dap is not None:
            self._emit("echo", command)

    def _cancel(self, after_id: Any | None) -> None:
        if after_id is not None:
            try:
                self._scheduler.after_cancel(after_id)
            except Exception:
                pass

    def _echo_settled(self, address: str, target: str) -> None:
        """Echo an analog value once it stops changing. A dragged slider sends many values.

        *target* names *address* in the line, as :meth:`_target` returned it.
        """
        self._cancel(self._analog_echo_ids.pop(address, None))

        def echo() -> None:
            # The last line that set_analog sent holds this value, because each job sends the
            # newest value.
            self._analog_echo_ids.pop(address, None)
            value = self._state.analog.get(address)
            if value is not None:
                self._echo(_patch_line({target: value}))

        self._analog_echo_ids[address] = self._scheduler.after(ECHO_SETTLE_MS, echo)

    def _post(self, callback: Callable[[], None]) -> bool:
        """Run *callback* on the UI thread, from any thread. Return False if it never will.

        This never calls Tk, so it never waits for the UI thread. The UI thread runs the
        callback at its next pump of the inbox, within ``POST_PUMP_MS``.
        """
        if self._closed:
            return False
        return self._inbox.post(callback)

    def post_to_ui(self, callback: Callable[[], None]) -> bool:
        """Run *callback* on the UI thread, from any thread. Return False if it never will.

        A view that runs work on a thread of its own posts the result here. A Console
        command's progress is one example.
        """
        return self._post(callback)

    def _report_job_error(self, exc: Exception) -> None:
        """Show the exception that a job on the action worker raised, as an error message.

        Any thread may call this.
        """
        text = f"A Simulator action failed: {_error_text(exc)}"
        self._post(lambda: self._message(text, "error"))

    def _report_action_error(
        self, token: int, text: str, on_error: Callable[[str], None] | None
    ) -> None:
        if token != self._token:
            return  # That simulation is gone. The next one gets the user's settings anyway.
        self._message(text, "error")
        if on_error is not None:
            on_error(text)

    def _submit(
        self,
        job: Callable[[], None],
        what: str,
        on_error: Callable[[str], None] | None = None,
        *,
        keep: bool = False,
    ) -> None:
        """Run *job* on the ordered action worker and report a failure as a message.

        *on_error* undoes the action. It runs only if the simulation refused the action. It does
        not run if the simulation stopped, restarted or never answered.

        If the simulation stops before the worker reaches *job*, the worker skips it, so the
        save and the end of that simulation do not wait for it. With *keep*, the worker runs
        *job* anyway, and a failure is shown even after the stop.
        """
        token = self._token

        def run() -> None:
            if token != self._token and not keep:
                return
            try:
                job()
            except Exception as exc:
                text = f"{what} failed: {exc}"
                if keep and token != self._token:
                    self._post(lambda: self._message(text, "error"))
                    return
                undo = None if _unavailable(exc) else on_error
                self._post(lambda: self._report_action_error(token, text, undo))

        self._run_serial(run)

    def _send(
        self,
        dap: Any,
        line: str,
        what: str,
        on_error: Callable[[str], None] | None = None,
        *,
        timeout: float | None = 10.0,
        wait: bool = True,
    ) -> None:
        """Send the console *line* on the action worker, and echo it.

        A refusal is reported and undone as :meth:`_submit` does. With *wait* False, nothing
        sees pyrung's answer.
        """
        self._echo(line)
        self._submit(lambda: dap.console(line, timeout=timeout, wait=wait), what, on_error)

    # ------------------------------------------------------------------
    # Read-only state
    # ------------------------------------------------------------------

    @property
    def session_name(self) -> str:
        """Name of the pyrung live session, for console text commands."""
        return self._session_name

    @property
    def status(self) -> SimStatus:
        return self._status

    @property
    def is_ready(self) -> bool:
        return self._status is SimStatus.READY and self._dap is not None

    @property
    def error(self) -> str | None:
        return self._error

    @property
    def write_error(self) -> str | None:
        """Return why the last program write failed, or None if it did not fail.

        :attr:`program_change` shows this text until a write succeeds or the simulation stops.
        """
        return self._write_error

    @property
    def error_detail(self) -> str | None:
        return self._error_detail

    @property
    def mode(self) -> str:
        """Return ``"run"`` or ``"stop"``, as the simulated PLC last reported it."""
        return self._dap.mode if self._dap is not None else "stop"

    @property
    def running(self) -> bool:
        """Return True while the PLC scans continuously (in RUN and not paused)."""
        return self._dap is not None and self._dap.running

    @property
    def scan_id(self) -> int | None:
        return self._dap.scan_id if self._dap is not None else None

    @property
    def speed(self) -> float:
        return self._speed

    @property
    def actual_speed(self) -> float | None:
        """Return the measured speed while free-running, if the simulation reports it."""
        return self._dap.actual_speed if self._dap is not None else None

    @property
    def clock(self) -> datetime | None:
        """Return the simulated PLC's date and time, or None while the program does not use them.

        The clock comes from the latest frame. The clock's own addresses, such as SD24, change
        only when a scan runs, so in STOP they do not show a time that the user just set.
        """
        return self._dap.clock if self._dap is not None and self._uses_clock else None

    @property
    def speed_text(self) -> str:
        """Return ``"1x"`` or ``"Max"``, or ``"1x (actual 0.6x)"`` if the simulation lags."""
        text = format_speed(self._speed)
        actual = self.actual_speed
        if self.running and self._speed > 0 and actual is not None and actual < self._speed * 0.9:
            text += f" (actual {format_speed(actual)})"
        return text

    @property
    def source_text(self) -> str:
        """Return who last moved the mode switch, e.g. ``"Moved to STEP by Console: step 10"``."""
        if self._dap is None:
            return ""
        source = self._dap.source
        origin = _ORIGIN_LABELS.get(source.get("origin", ""), "")
        if not origin:
            return ""
        command = source.get("command", "")
        position = SWITCH_LABELS[self.switch_position]
        return f"Moved to {position} by {origin}{f': {command}' if command else ''}"

    @property
    def known_tags(self) -> frozenset[str]:
        return self._dap.known_tags if self._dap is not None else frozenset()

    @property
    def status_text(self) -> str:
        status = self._status
        if status is SimStatus.READY:
            scan = self.scan_id
            scan_text = f" | Scan {scan}" if scan is not None else ""
            return f"{SWITCH_LABELS[self.switch_position]}{scan_text}"
        if status is SimStatus.WAITING:
            seconds = self._waited_ms // 1000
            return f"Preparing the workspace...{f' ({seconds}s)' if seconds else ''}"
        if status is SimStatus.STARTING:
            return "Starting..."
        if status is SimStatus.FAILED:
            return "Not available"
        return "Simulation off"

    @property
    def summary_text(self) -> str:
        """Return a word or two for the main window's Test legend, such as ``"on :502"``."""
        if not self._enabled:
            return "off"
        if self._status is SimStatus.FAILED:
            return "failed"
        if not self.is_ready:
            return "starting"
        if self.modbus_available:
            port = self._modbus_info.get("port") or self._state.modbus_port
            return f"on :{port}"
        return "on"

    @property
    def values(self) -> dict[str, PlcValue]:
        """Return the latest values read over Modbus, keyed by CLICK address."""
        return dict(self._values)

    @property
    def forces(self) -> dict[str, PlcValue]:
        """Return the active forces by CLICK address. They stay in step with the simulation."""
        return dict(self._state.forces)

    @property
    def waiting_forces(self) -> frozenset[str]:
        """Return the CLICK addresses whose force waits for a rung.

        No rung in the simulation uses such an address, so its force holds nothing. pyrung
        applies the force once the simulation runs a program with a rung that uses the
        address. Each address is also in :attr:`forces`, so a force that the user released
        before pyrung answers is not listed. ``DapService.waiting_forces`` holds pyrung's
        table, from its frames and its answers.
        """
        dap = self._dap
        if dap is None:
            return frozenset()
        forces = self._state.forces
        return frozenset(a for a in self._addressed(dap.waiting_forces) if a in forces)

    @property
    def pending(self) -> dict[str, PlcValue]:
        """Return the writes that wait for the next scan, by CLICK address."""
        if self._dap is None:
            return {}
        return {self.to_address(k): v for k, v in self._dap.pending_patches.items()}

    @property
    def tag_hints(self) -> dict[str, dict[str, Any]]:
        """Return pyrung's per-tag hints (min/max ranges, choices), keyed by CLICK address."""
        if self._dap is None:
            return {}
        return {self.to_address(k): v for k, v in self._dap.tag_hints.items()}

    @property
    def run_hint_seen(self) -> bool:
        return self._state.run_hint_seen

    @property
    def modbus_port(self) -> int:
        return self._state.modbus_port

    @property
    def modbus_info(self) -> dict[str, Any]:
        return dict(self._modbus_info)

    @property
    def modbus_available(self) -> bool:
        """Return True if the simulation's Modbus server is up and accepting clients."""
        info = self._modbus_info
        return self.is_ready and bool(info.get("running")) and not info.get("error")

    @property
    def modbus_text(self) -> str:
        if self._dap is None:
            return "Modbus: off"
        info = self._modbus_info
        if not info:
            return "Modbus: starting..."
        host = info.get("host") or MODBUS_HOST
        port = info.get("port") or self._state.modbus_port
        if info.get("error"):
            return f"Modbus {host}:{port} unavailable: {info['error']}"
        if not info.get("running"):
            return "Modbus: not running"
        own = 1 if self._modbus_connected else 0
        clients = max(0, int(info.get("clients") or 0) - own)
        return f"{host}:{port} \N{BLACK CIRCLE} {clients} client{'s' if clients != 1 else ''}"

    @property
    def layout(self) -> PanelLayout | None:
        return self._layout

    @property
    def layout_error(self) -> str | None:
        return self._layout_error

    @property
    def notice(self) -> str | None:
        """Return a message about restored settings. It stays until the user dismisses it."""
        return self._notice

    @property
    def stop_notice(self) -> str | None:
        """The notice that the program stops at a marker, or None.

        The workspace holds pyrung's ``undecoded()`` marker in place of a rung that ClickNick
        could not read, and ``as_drawn()`` in place of a rung that CLICK's Syntax Check
        refuses. pyrung leaves out every rung after a marker in the same program. The notice
        names each rung. For an ``as_drawn()`` rung it also gives CLICK's reason and error.
        A launch and a write that goes through read the markers from the ``src/plc`` that
        pyrung loads (``read_program_stops``), so a hand edit of the markers counts. If that
        read fails, the notice names the rungs that ClickNick found before (``_adopt_stops``).
        It is None while no simulation runs.
        """
        if self._dap is None or not self._program_stops:
            return None
        from .services.analysis_service import simulation_stop_notice

        return simulation_stop_notice(self._program_stops)

    @property
    def restored_forces(self) -> int:
        """Return how many forces were restored, until released or dismissed."""
        return self._restored_forces if self._state.forces else 0

    @property
    def restored_links(self) -> int:
        """Return how many bench links were restored, until discarded or dismissed."""
        return self._restored_links if self._state.links else 0

    @property
    def bench_links(self) -> dict[str, BenchLink]:
        """Return the bench changes that the user chose, by feedback address."""
        return dict(self._state.links)

    @property
    def bench_wiring(self) -> bool:
        """Return False while every bench change is set aside."""
        return self._state.bench_wiring

    @property
    def links(self) -> tuple[WiredLink, ...]:
        """Return every link as the simulation reports it, or the bench changes while it is off.

        While the simulation runs, the rows are pyrung's link listing. A bench row is marked
        ``waiting`` while pyrung's latest word lists its feedback in
        ``DapService.waiting_links``, so the mark follows a frame or an answer that came after
        the listing.
        """
        rows = self._link_rows
        waiting = self._waiting_ends()
        if rows is None:
            return tuple(
                WiredLink(
                    address,
                    link.enable,
                    "bench",
                    link.trigger,
                    link.response,
                    enabled=link.enabled,
                    waiting=address in waiting,
                )  # fmt: skip
                for address, link in self._state.links.items()
            )
        return tuple(
            replace(row, waiting=row.source == "bench" and row.feedback in waiting) for row in rows
        )

    @property
    def waiting_links(self) -> dict[str, str]:
        """Return the bench links and cuts that wait for a rung, by feedback address.

        No rung in the simulation uses the feedback or the enable of such a link, so it does
        nothing. pyrung applies a bench link once the simulation runs a program with rungs that
        use both ends. It applies a cut once the simulation runs a program that links the
        feedback. Each value says which end no rung uses: ``feedback``, ``enable`` or ``both``.
        Each address is also in :attr:`bench_links`, so a link that the user removed before
        pyrung answers is not listed. ``DapService.waiting_links`` holds pyrung's table, from
        its frames and its answers.
        """
        chosen = self._state.links
        return {a: end for a, end in self._waiting_ends().items() if a in chosen}

    def _waiting_ends(self) -> dict[str, str]:
        """Return the end that waits of each link in pyrung's table, by feedback address."""
        dap = self._dap
        if dap is None:
            return {}
        return self._addressed({key: entry.end for key, entry in dap.waiting_links.items()})

    def driving_link(self, address: str) -> WiredLink | None:
        """Return the link that drives *address* right now, or None. A cut drives nothing."""
        for link in self.links:
            if link.feedback == address and link.active and not link.cut:
                return link
        return None

    def project_link(self, address: str) -> WiredLink | None:
        """Return the program's own link on *address*, whether or not it is active."""
        for link in self.links:
            if link.feedback == address and link.source == "project":
                return link
        return None

    @property
    def plc_data_path(self) -> Path | None:
        return self._plc_data_path

    def _tag_maps(self) -> tuple[Mapping[str, int], Mapping[int, str]]:
        """Return the tag names of the program that the simulation runs.

        These are the names that its workspace was generated with (``project_tag_to_addr_key``).
        The session takes them when it launches or writes the program. The process runs that
        program until the next launch or write, so frames and commands use these names even
        after a CLICK save renamed tags. While nothing runs, return the names of the workspace
        that a launch would read.
        """
        if self._program_names is not None:
            return self._program_names
        analysis = self._get_analysis()
        if analysis is None:
            return {}, {}
        return analysis.project_tag_to_addr_key, analysis.project_addr_key_to_tag

    def to_tag(self, address: str) -> str:
        """Return the running program's tag name for a CLICK *address*, or the address if none."""
        normalized = normalize_address(address)
        if normalized is None:
            return address
        tag = self._tag_maps()[1].get(get_addr_key(*parse_address(normalized)))
        return tag or normalized

    def _target(self, address: str) -> str:
        """Return how a console line that ClickNick sends names the CLICK *address*.

        The line uses the running program's tag name when the latest frame lists that name
        (``program_tags``), and the name of pyrung's system tag on an SC or SD address that
        has one. It uses the address otherwise. pyrung refuses a name that no rung names,
        even when the TagMap maps it, but it accepts the address of that name. The name is
        returned without quotes. A line puts it in quotes when it holds whitespace
        (:func:`name_word`). A ``mode run`` line keys its JSON by the bare name.
        """
        tag = self.to_tag(address)
        normalized = normalize_address(address)
        if normalized is None:
            return address
        if get_addr_key(*parse_address(normalized)) in system_tag_keys():
            return tag
        dap = self._dap
        tags = None if dap is None else dap.program_tags
        if tags is not None and tag in tags:
            return tag
        return normalized

    def _targets(self, values: Mapping[str, PlcValue]) -> dict[str, PlcValue]:
        """Return *values* keyed by :meth:`_target` instead of CLICK address."""
        return {self._target(address): value for address, value in values.items()}

    def link_countdown(self, address: str) -> int | None:
        """Return the simulated ms before the link that drives *address* flips it.

        Return None unless the link's delay is counting.
        """
        return self._links_pending.get(address) if self._dap is not None else None

    def to_address(self, key: str) -> str:
        """Return the CLICK address for a pyrung tag or address. Unmapped names pass through."""
        address = normalize_address(key)
        if address is not None:
            return address
        addr_key = self._tag_maps()[0].get(key)
        if addr_key is None:
            return key
        return format_address_display(*parse_addr_key(addr_key))

    def find_address(self, text: str) -> str | None:
        """Return the CLICK address that a user means by *text*, or None if there is none.

        *text* is an address or a nickname of the running program, in any case. It can have
        quotes around it, as in a Console line. A nickname with the same case comes first.
        """
        name = text.strip()
        if len(name) > 1 and name[0] in "'\"" and name[-1] == name[0]:
            name = name[1:-1]
        address = normalize_address(self.to_address(name))
        if address is not None:
            return address
        folded = name.casefold()
        for tag, key in self._tag_maps()[0].items():
            if tag.casefold() == folded:
                return format_address_display(*parse_addr_key(key))
        for tag, system in system_tag_addresses().items():
            if tag.casefold() == folded:
                return system
        return None

    @property
    def addressed_tags(self) -> list[str]:
        """Return the names in ``known_tags`` that stand for a CLICK address, sorted.

        pyrung also has names of its own, such as the ``_TT`` of a timer.
        """
        return sorted(t for t in self.known_tags if normalize_address(self.to_address(t)))

    # ------------------------------------------------------------------
    # Why
    # ------------------------------------------------------------------

    def _ladder_dir(self) -> Path | None:
        """Return the workspace whose CSVs hold the rungs that the simulation runs, or None."""
        from .services.analysis_service import AnalysisStatus

        analysis = self._get_analysis()
        if (
            analysis is None
            or analysis.status is not AnalysisStatus.READY
            or not self._runs_workspace_program(analysis)
        ):
            return None
        return self._program_dir

    def _running_program(self) -> tuple:
        """Return what tells the program that runs from every other program of this process.

        It changes when ClickNick writes a program, and when another client reloads one.
        """
        return self._program_source, self._dap.other_reloads if self._dap is not None else 0

    def ask_why(
        self,
        address: str,
        done: Callable[[WhyAnswer | str], None],
        *,
        traced_from: WhyAnswer | None = None,
    ) -> None:
        """Ask pyrung why *address* has its value, and match the answer to CLICK's rungs.

        *done* runs on the UI thread with the answer, or with a sentence that says why there is
        none. It never runs if the simulation stops or restarts first.

        ClickNick reads the rungs once for each program that runs, at the first question. If the
        workspace holds another program by then, the answer has pyrung's text and no rungs. A
        question asked during a write waits for it, and the new program answers. This then asks
        again, with the names and the rungs of the new program.

        The answer is about the last scan. With *traced_from*, it is about the scan of that
        answer. If the PLC restarted or got another program since then, that scan is gone, and
        *done* gets a sentence that says so.
        """
        from .services.dap_service import DapRequestError
        from .services.why_rungs import explain, read_ladder

        dap = self._dap
        if dap is None:
            done("The simulation is not running.")
            return
        token = self._token
        program = self._running_program()
        names = self._tag_maps()[0]
        known = self._ladder if program == self._ladder_program else None
        folder = self._ladder_dir() if known is None else None
        line = f"why {name_word(self.to_tag(address))}"
        scan = traced_from.scan if traced_from is not None else None
        if scan is not None:
            line = f"{line}@{scan}"

        def moment() -> tuple:
            return token, program, dap.other_reloads, dap.runs

        def to_address(tag: str) -> str:
            key = names.get(tag)
            if key is not None:
                return format_address_display(*parse_addr_key(key))
            return system_tag_addresses().get(tag) or normalize_address(tag) or tag

        gone = (
            f"The simulation can no longer show scan {scan}, because the PLC restarted "
            "or got another program since then. Click Refresh to see the last scan."
        )

        def is_stale() -> bool:
            """Return True if this answer has no use. Ask again if another program gave it."""
            if token != self._token:
                return True
            if program == self._running_program():
                return False
            if scan is not None:
                done(gone)
            else:
                self.ask_why(address, done)
            return True

        def show(why: Mapping[str, Any], ladder: Ladder | None, asked_in: tuple) -> None:
            if is_stale():
                return
            if ladder is not known:
                # A build may have replaced the CSVs while they were read.
                if self._ladder_dir() is None:
                    ladder = None
                else:
                    self._ladder, self._ladder_program = ladder, program
            done(replace(explain(address, why, ladder, to_address), moment=asked_in))

        def fail(text: str) -> None:
            if not is_stale():
                done(text)

        def read(why: Mapping[str, Any], asked_in: tuple) -> None:
            ladder = known
            if folder is not None:
                try:
                    ladder = read_ladder(folder)
                except Exception:
                    traceback.print_exc()
            self._post(partial(show, why, ladder, asked_in))

        def ask() -> None:
            asked_in = moment()
            why, error = None, ""
            try:
                why = dap.console(line, timeout=30.0)["why"]
            except DapRequestError as exc:
                error = str(exc)
                if scan is not None:
                    error = (
                        f"The simulation cannot show scan {scan}: {error.rstrip('.')}. "
                        "Click Refresh to see the last scan."
                    )
            except Exception as exc:
                error = _error_text(exc)
            # pyrung numbers the scans of each run from 1. After a restart, the same number can
            # be another scan. The check follows the answer, because the frames before it count.
            if scan is not None and traced_from.moment != moment():
                error = gone
            if why is None or error:
                self._post(partial(fail, error))
                return
            # The worker is free for the user's next action while the CSVs are read.
            self._run_background(partial(read, why, asked_in), "sim-why")

        self._submit(ask, "Asking why")

    def _addressed(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Return *values* keyed by CLICK address instead of pyrung tag name.

        Skip any tag that has no CLICK address.
        """
        found: dict[str, Any] = {}
        for key, value in values.items():
            address = self.to_address(key)
            if normalize_address(address) == address:
                found[address] = value
        return found

    def _save_now(self) -> None:
        self._save_after_id = None
        path = self._state_path
        if path is None:
            return
        state = self._state
        layout = self._layout
        # The list of modules would leave out a module that ClickNick does not know.
        if layout is not None and layout.has_cpu and not layout.unknown:
            state = replace(state, modules=layout.modules)
        try:
            save_state(path, state, workspace=self._settings_workspace())
        except OSError as exc:
            self._message(f"Could not save simulator settings to {path}: {exc}", "error")
            return
        self._unsaved = False
        self._saved_settings = _file_bytes(path)

    def _schedule_save(self) -> None:
        if self._state_path is None or self._closed:
            return
        self._unsaved = True
        self._cancel(self._save_after_id)
        self._save_after_id = self._scheduler.after(SAVE_DELAY_MS, self._save_now)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _set_notice(self, text: str, level: MessageLevel = "progress") -> None:
        self._notice, self._notices = text, self._notices + 1
        self._message(text, level)
        self._emit("desired")

    def _plc_data_changed(self) -> bool:
        """Return True if the PLC data file changed since the session last recorded its time.

        Record the new modification time.
        """
        mtime = _mtime(self._plc_data_path)
        if mtime is None or (self._plc_data_mtime is not None and mtime <= self._plc_data_mtime):
            return False
        self._plc_data_mtime = mtime
        self._remember_plc_data()
        return True

    def _adopt_snapshot(self, path: Path) -> None:
        """Set the switches and analog inputs from the PLC data file at *path*.

        pyclickplc raises ``PlcDataReadError`` when it cannot tell what some Text addresses
        hold. The session then sets the switches and analog inputs from the other addresses.
        Its notice names the skipped ones once the next launch succeeds (``_on_launched``).
        pyrung skips the same addresses when it loads the file at launch. pyrung names them in
        a console output event, and ClickNick does not show that event. So the user reads this
        notice and nothing else about them.
        """
        from pyclickplc import PlcDataReadError

        self._plc_data_warning = None
        skipped: tuple[str, ...] = ()
        try:
            snapshot = self._snapshot_reader(path)
        except PlcDataReadError as exc:
            snapshot, skipped = exc.values, exc.addresses
        except (OSError, ValueError) as exc:
            self._message(f"Could not read PLC data {path}: {exc}", "error")
            return
        layout = self._layout
        if layout is not None and layout.cards:
            inputs: Iterable[str] = layout.addresses("input")
            analog_inputs: Iterable[str] = layout.addresses("analog_in")
        else:
            inputs = [a for a in snapshot if a.startswith("X")]
            analog_inputs = ()
        self._pressed.clear()
        self._state = adopt_snapshot(
            self._state, snapshot, inputs=inputs, analog_inputs=analog_inputs
        )
        self._schedule_save()
        loaded = (
            f"Loaded PLC data from {path.name}. The switches and analog inputs now have its values."
        )
        if not skipped:
            self._set_notice(loaded)
            return
        self._plc_data_warning = (
            f"{loaded}\nClickNick cannot tell what {_address_ranges(skipped)} hold in "
            f"{path.name}. The simulation started with them at their power-on values. CLICK "
            "writes a Text comma without quotes. A comma next to an empty Text address can then "
            "belong to more than one address. To load those addresses, replace the comma in "
            "their Text values in CLICK and save the PLC data file again."
        )

    def _follow_program(self) -> bool:
        """Restart a failed simulation if CLICK saved a program since. Return True if it did.

        A running simulation never changes program by itself. It offers
        :attr:`program_change` until the user writes the new program.
        """
        from .services.analysis_service import AnalysisStatus

        if self._status is not SimStatus.FAILED or self._dap is not None:
            return False
        analysis = self._get_analysis()
        if (
            analysis is None
            or analysis.status is AnalysisStatus.BUILDING
            or analysis.generation == self._program_generation
        ):
            return False
        self.restart()
        return True

    @property
    def _write_position(self) -> SwitchPosition:
        """Return the position that a write goes back to.

        While the position is held, that is the user's position. Otherwise it is the switch.
        """
        return self._desired_position if self._position_held else self.switch_position

    def _write_actions(self) -> tuple[ProgramAction, ...]:
        if self._writing or self._console_commands:
            return ()  # Allow one write at a time, and none while a Console command runs.
        actions: tuple[ProgramAction, ...] = (
            ("run_time_edit", "stop_and_write") if self._write_position == "run" else ("write",)
        )
        return (*actions, "restart") if self._write_error else actions

    def _save_count(self) -> int | None:
        return None if self._get_save_count is None else self._get_save_count()

    def _analog_channels(self) -> frozenset[str]:
        """Return the DF registers of the configured analog channels, which are hardware."""
        layout = self._layout
        if layout is None:
            return frozenset()
        kinds = ("analog_in", "analog_out")
        return frozenset(a for kind in kinds for a in layout.addresses(kind))

    def _carry_plan(self, analysis: AnalysisService) -> CarryPlan:
        """Return what writing the program of *analysis* would do to the forces and links.

        The plan covers the forces and links that the last frame showed.
        """
        old = self._tag_maps()
        dap = self._dap
        forces = dict(dap.forces) if dap is not None else {}
        links = {
            self.to_tag(row.feedback): None if row.enable is None else self.to_tag(row.enable)
            for row in self._link_rows or ()
            if row.source == "bench"
        }
        new = (analysis.project_tag_to_addr_key, analysis.project_addr_key_to_tag)
        return plan_carry(old, new, forces, links, self._analog_channels())

    def _to_compare(self, analysis: AnalysisService) -> bool:
        """Return True if build *analysis* is not yet compared with the running program."""
        from .services.analysis_service import AnalysisStatus

        return (
            self.is_ready
            and not self._writing
            and not self._write_error
            and self._program_source is not None
            and self._program_names is not None
            and analysis.status is AnalysisStatus.READY
            and analysis.generation not in (self._examined, self._program_generation)
        )

    @property
    def program_change(self) -> ProgramChange | None:
        """Return the program that CLICK or the workspace holds, if the simulation runs another."""
        from .services.analysis_service import AnalysisStatus

        analysis = self._get_analysis()
        if not self.is_ready or analysis is None:
            return None
        new_build = analysis.generation != self._program_generation
        if not new_build and not self._source_changed:
            return None
        failed = (
            "After the last write, ClickNick could not read where the forces and links went"
            if self._write_unread
            else "Could not write the program"
        )
        tail = (
            f" {failed}: {self._write_error}. Restart starts a new "
            "simulation from the workspace as it is now (CLICK's last save and any edits), "
            "from power-on values or the PLC data file."
            if self._write_error
            else ""
        )
        carry = self._carry_plan(analysis).notice
        if carry:
            tail = f" {carry}{tail}"  # Say what a write would do before the user writes.
        if self._console_commands and not self._writing:
            tail += (
                " A Console command is still running. You can write the program once it ends. "
                "Type stop to cancel it."
            )
        if self._recording is not None:
            tail += " A recording runs. Stop it before you write the program."
        if new_build:
            if analysis.status is AnalysisStatus.FAILED:
                text = (
                    "Could not build the workspace from CLICK's last save. The simulation still "
                    "runs the previous program."
                )
                if analysis.error:
                    text = f"{text} The error was: {analysis.error}"
                return ProgramChange("unconverted", text)
            if analysis.status is not AnalysisStatus.READY:
                return None  # The build is not finished.
            if self._to_compare(analysis):
                return None  # _examine_build compares this build first.
            saves = self._save_count()
            if saves is not None and saves == self._program_saves:
                return ProgramChange(
                    "rebuilt",
                    "The workspace was rebuilt from CLICK's last save (Reload from CLICK or a "
                    "Sync). The simulation runs the previous program until you write it." + tail,
                    self._write_actions(),
                )
            return ProgramChange(
                "save",
                "CLICK saved a new program. The simulation runs the previous one until you "
                "write it." + tail,
                self._write_actions(),
            )
        return ProgramChange(
            "source",
            "The workspace's ladder source changed. The simulation runs the program it "
            "started with until you write it." + tail,
            self._write_actions(),
        )

    def _runs_workspace_program(self, analysis: AnalysisService) -> bool:
        """Return True if the workspace certainly holds the program that the simulation runs.

        The check compares the folder, the tag names, and ``src/plc`` and ``run.py`` as the
        session read them when it launched or wrote the program. A file that cannot be read
        proves nothing, so the answer is then False.
        """
        names = self._program_names
        watch = self._program_source
        return (
            names is not None
            and watch is not None
            and analysis.project_dir == self._program_dir
            and dict(names[0]) == dict(analysis.project_tag_to_addr_key)
            and dict(names[1]) == dict(analysis.project_addr_key_to_tag)
            and watch.same()
        )

    def _examine_build(self) -> bool:
        """Compare the latest finished build with the program that the simulation runs.

        If the build's workspace holds the same program, record that build as the running one.
        The session then does not offer it as a change. This happens after a Sync or a Reload
        from CLICK that leaves the program as it was. Each build is compared once. Return True
        if this call compared a build.
        """
        analysis = self._get_analysis()
        if analysis is None or not self._to_compare(analysis):
            return False
        self._examined = analysis.generation
        if self._runs_workspace_program(analysis):
            self._program_generation = analysis.generation
            self._program_saves = self._save_count()
            self._source_changed = False
        return True

    def _check_program(self) -> None:
        """Check for an edit to the workspace source, and tell listeners when the offer changes."""
        watch = self._program_source
        if watch is not None and self.is_ready and not self._writing:
            self._source_changed = watch.changed()
        self._examine_build()
        change = self.program_change
        if change != self._shown_change:
            self._shown_change = change
            self._emit("desired")

    def _restart_if_due(self) -> None:
        """Run the restart that :meth:`_restart_when_free` asked for, unless a write or build runs.

        If the restart is refused for any other reason, drop it. The simulation then runs on
        until the user restarts it.
        """
        from .services.analysis_service import AnalysisStatus

        if not self._restart_due or self._writing:
            return
        analysis = self._get_analysis()
        if (
            self._dap is not None
            and analysis is not None
            and analysis.status is AnalysisStatus.BUILDING
        ):
            return  # The watch tick asks again.
        self._restart_due = False
        self.restart()

    def _restart_when_free(self) -> None:
        """Restart now, or once the write in flight is answered and no build runs."""
        self._restart_due = True
        self._restart_if_due()

    def _watch_tick(self) -> None:
        self._watch_after_id = None
        if self._closed or not self._enabled:
            return
        self.refresh_layout()
        if self.is_ready and self._plc_data_path is not None:
            if self._plc_data_changed():
                if self._writing:
                    self._message(
                        "The PLC data file changed. The simulation restarts from it once the "
                        "program is written."
                    )
                else:
                    self._message("The PLC data file changed. Restarting the simulation from it...")
                self._adopt_snapshot(self._plc_data_path)
                self._restart_due = True
        if not self._follow_program():  # A launch also does any restart that is due.
            self._restart_if_due()
        self._check_program()
        self._watch_after_id = self._scheduler.after(WATCH_MS, self._watch_tick)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        """Return True from :meth:`turn_on` to :meth:`turn_off`, even while starting or failed."""
        return self._enabled

    def turn_on(self) -> None:
        """Start the simulation. It keeps running, with or without windows, until turned off.

        The app never calls this at launch. A subprocess and a listening Modbus port start only
        when the user asks for them.
        """
        if self._closed:
            return
        if self._enabled:
            self._emit("status")
            return
        self._enabled = True
        self._waited_ms = 0
        self.refresh_layout()
        if self._watch_after_id is None:
            self._watch_after_id = self._scheduler.after(WATCH_MS, self._watch_tick)
        self.start()

    def _set_status(self, status: SimStatus) -> None:
        self._status = status
        if status is not SimStatus.FAILED:
            self._error = None
            self._error_detail = None
        self._emit("status")

    def _disconnect_modbus(self) -> None:
        service = self._modbus
        self._modbus = None
        self._modbus_connected = False
        self._values = {}
        self._analog_queued.clear()
        if service is not None:

            def job() -> None:
                try:
                    service.disconnect()
                except Exception:
                    pass

            self._run_background(job, "sim-modbus-stop")

    def _stop_dap(self, *, died: bool = False) -> None:
        """Terminate the simulation and its Modbus client. Leave the status as it is.

        Nothing here waits for pyrung. Unless the process *died*, the session sends pyrung a
        ``stop`` at once, which ends a ``step N`` or ``run`` that holds pyrung's answers.
        Then the action worker saves a recording that runs, as Stop recording saves it, and
        terminates the process. The worker does that after the lines that it already holds
        for the process, so a save that the user asked for comes first. The next launch
        waits for the process to end (:meth:`_wait_for_stop`).
        """
        self._token += 1
        self._cancel(self._modbus_info_after_id)
        self._modbus_info_after_id = None
        self._disconnect_modbus()
        self._modbus_info = {}
        self._pressed.clear()
        self._link_rows = None
        self._links_pending = {}
        self._links_revision_seen = None
        self._links_synced = False
        self._links_refetch = False
        self._program_names = None
        self._program_stops = ()
        self._stops_reading = None
        self._program_dir = None
        self._program_source = None
        self._source_changed = False
        self._examined = -1
        self._writing = False
        self._write_error = None
        self._write_unread = False
        self._position_held = False
        self._restart_due = False
        recording, path = self._recording, self.recording_path
        self._recording, self._recording_dir = None, None
        dap = self._dap
        self._dap = None
        if recording is not None and (dap is None or died or path is None):
            # pyrung keeps a recording only in the process, so it ends with the process.
            self._message(
                f"The recording '{recording}' ended without being saved, because the "
                "simulation stopped.",
                "error",
            )
            recording = None
        if dap is None:
            return
        if died:
            self._run_background(dap.terminate, "sim-dap-stop")
            return
        try:
            dap.console("stop", wait=False)
        except Exception:
            pass  # The process is gone, and terminate() below has nothing to wait for.
        stopped = threading.Event()
        self._stopped, self._stopped_dap = stopped, dap
        show = self._show_saved()

        def job() -> None:
            try:
                if recording is not None and path is not None:
                    self._save_on_stop(dap, recording, path, show)
            finally:
                dap.terminate()
                stopped.set()

        self._run_serial(job)

    def _save_on_stop(
        self, dap: Any, recording: str, path: Path, show: Callable[[str], None]
    ) -> None:
        """Save *recording* to *path* before *dap* ends. The action worker calls this."""
        try:
            body = dap.console(f'record save "{path}"', timeout=RECORDING_SAVE_TIMEOUT)
        except Exception as exc:
            text = f"The recording '{recording}' ended without being saved: {exc}"
            self._post(lambda: self._message(text, "error"))
            return
        # pyrung's answer starts "Recording stopped. Saved ...".
        answer = str(body.get("result") or "").removeprefix("Recording stopped. ")
        text = f"The recording ended with its simulation. {answer}"
        self._post(lambda: show(text.rstrip()))

    def _wait_for_stop(self) -> None:
        """Wait until the simulation that stopped last has ended. A launch thread calls this.

        The wait lasts at most ``STOP_WAIT_S``. Then this terminates that process itself, so
        that the new process can take the Modbus port, and a save still in progress fails
        with a message.
        """
        stopped, dap = self._stopped, self._stopped_dap
        if not stopped.wait(STOP_WAIT_S) and dap is not None:
            dap.terminate()

    def _flush_save(self) -> None:
        """Write a change that waits to be saved, or whose save failed."""
        if self._unsaved:
            self._cancel(self._save_after_id)
            self._save_now()

    def _shutdown(self) -> None:
        self._stop_dap()
        for name in ("_analysis_after_id", "_watch_after_id"):
            self._cancel(getattr(self, name))
            setattr(self, name, None)
        self._waited_ms = 0
        self._flush_save()
        if self._status is not SimStatus.IDLE:
            self._set_status(SimStatus.IDLE)

    def turn_off(self) -> None:
        """Stop the simulation. Windows observing it stay open and offer to start it again."""
        if not self._enabled:
            return
        self._enabled = False
        self._message("Simulation off.", "progress")
        self._shutdown()

    def _fail(self, reason: str, detail: str | None = None) -> None:
        self._status = SimStatus.FAILED
        self._error = reason
        self._error_detail = detail
        self._message(f"Cannot start simulation: {reason}", "error")
        self._emit("status")

    @staticmethod
    def _analysis_failure(analysis: AnalysisService) -> tuple[str, str | None]:
        if analysis.project_dir is None:
            guidance = ""
        elif analysis.project_is_current:
            guidance = "Open the workspace to inspect the generated source. "
        elif analysis.failure_note_written:
            # The failure left the workspace's code of an earlier build and wrote the note that
            # says so. An edit there would start from that build, so the text offers none.
            guidance = (
                "The workspace still holds the code from an earlier build, and may not match "
                "CLICK's project. "
            )
        else:
            # No note, as when the paired folder moved. The error says what to do.
            guidance = ""
        error = f"{analysis.error}\n" if analysis.error else ""
        return (
            f"Could not build the workspace.\n{error}{guidance}Nickname editing is still available.",
            analysis.error_detail,
        )

    def _fail_analysis(self, analysis: AnalysisService) -> None:
        self._fail(*self._analysis_failure(analysis))

    @staticmethod
    def _stand_in_reason(csv_dir: Path) -> str | None:
        """Return why the program must not run, or None if it may.

        The program must not run if ``program_save`` put an empty stand-in rung in place of a
        rung that ClickNick cannot read. It does that inside a For loop and for a ``next()``.
        The simulation would run the empty rung and look fine. Every other such rung is
        laddercodec's UNDECODED marker, and the program runs up to it
        (:attr:`stop_notice`). A finding with no rung number is not a reason either. It means
        that laddercodec could not read the program's CSV back. No rung was replaced, the CSV
        still holds every rung, and pyrung parses that CSV itself.
        """
        from .ladder.program import (
            compare_lists_in_red,
            describe_legacy_encoding,
            stand_in_findings,
            stand_in_fix,
        )

        found = stand_in_findings(csv_dir)
        if not found:
            return None
        lines = [f"  {describe_legacy_encoding(item)}" for item in found[:UNREADABLE_LISTED]]
        if len(found) > UNREADABLE_LISTED:
            lines.append(f"  ...and {len(found) - UNREADABLE_LISTED} more")
        one = len({(item.file, item.rung) for item in found}) == 1
        head = "this rung from CLICK as it is" if one else "these rungs from CLICK as they are"
        without = "it" if one else "them"
        fix = stand_in_fix(found, one=one)
        return (
            f"ClickNick cannot copy {head}, so the simulation would run without {without}.\n"
            + "\n".join(lines)
            + (f"\n{fix}" if fix else "")
            + f"\n{compare_lists_in_red(one=one)}"
        )

    def _workspace_problem(self, analysis: AnalysisService | None) -> tuple[str, str | None] | None:
        """Return why the workspace's program cannot run now, as (reason, detail), or None.

        A launch, a write and a Restart all run this check first. It needs a conversion that
        succeeded, a workspace that holds it, a ``run.py``, and no stand-in rung
        (:meth:`_stand_in_reason`). If a build is under way, the caller waits for it or
        refuses.
        """
        from .services.analysis_service import AnalysisStatus

        if analysis is None:
            return (
                "ClickNick has not started building the workspace. Save the project in "
                "CLICK, then try again.",
                None,
            )
        if analysis.status is AnalysisStatus.FAILED:
            return self._analysis_failure(analysis)
        if not analysis.is_available or not analysis.project_is_current:
            return "ClickNick has not finished building the workspace.", None
        project_dir = analysis.project_dir
        if project_dir is None:
            return (
                "ClickNick has not generated the workspace. Save the project in CLICK, then "
                "try again.",
                None,
            )
        # A rebuild empties this folder before it regenerates it, so the folder can exist
        # before run.py is written.
        if not (project_dir / "run.py").is_file():
            return (
                f"the workspace at {project_dir} has no run.py. Save the project in CLICK, "
                "then try again.",
                None,
            )
        stand_in = self._stand_in_reason(project_dir / "csv")
        return None if stand_in is None else (stand_in, None)

    def _adopt_stops(self, reading: _StopsReading) -> bool:
        """Record where the running program stops, from *reading*. Return whether it changed.

        If the stops changed, send the stop notice to the Console. A launch clears them first,
        so each launch sends it.

        If the read failed, keep the stops that the program had. If it had none, use the
        markers in the latest build of CLICK's save. Then send the failure as an error, so
        that the window shows it.
        """
        if reading.error is None:
            stops = reading.rungs
            self._stops_reading = reading
        else:
            stops = self._program_stops or self._built_stops()
            self._stops_reading = None
            text = (
                f"ClickNick could not read src/plc to find where the program stops: {reading.error}"
            )
            if stops:
                text += (
                    "\nThe notice about the rungs that the simulation does not run may be out "
                    "of date."
                )
            self._message(text, "error")
        changed = stops != self._program_stops
        self._program_stops = stops
        if changed and (notice := self.stop_notice) is not None:
            self._message(notice, "progress")
        return changed

    def _built_stops(self) -> tuple[ProgramStop, ...]:
        """Return the rungs that hold a marker in the latest build of CLICK's save."""
        analysis = self._get_analysis()
        return analysis.program_stops if analysis is not None else ()

    def _refuse(self, text: str) -> None:
        """Say why a write or Restart did not happen. The simulation runs on as it was."""
        self._refusal = text
        self._notice, self._notices = text, self._notices + 1
        self._message(text, "error")
        self._emit("desired")

    def _clear_refusal(self) -> None:
        if self._refusal is not None and self._notice == self._refusal:
            self._notice, self._notices = None, self._notices + 1
            self._emit("desired")
        self._refusal = None

    def _wait_for_analysis(self) -> None:
        """Poll for the conversion again, or fail once the wait reaches ANALYSIS_TIMEOUT_MS.

        Every path that waits for the conversion calls this method, so none waits forever.
        """
        if self._waited_ms >= ANALYSIS_TIMEOUT_MS:
            self._fail(f"the workspace was still not built after {ANALYSIS_TIMEOUT_MS // 1000} s.")
            return
        self._cancel(self._analysis_after_id)
        self._analysis_after_id = self._scheduler.after(ANALYSIS_POLL_MS, self._poll_analysis)
        self._set_status(SimStatus.WAITING)
        self._waited_ms += ANALYSIS_POLL_MS

    def _poll_analysis(self) -> None:
        from .services.analysis_service import AnalysisStatus

        self._analysis_after_id = None
        if self._closed or not self._enabled:
            return
        analysis = self._get_analysis()
        if analysis is not None and analysis.is_available:
            self.start()
            return
        if analysis is not None and analysis.status is AnalysisStatus.FAILED:
            self._fail_analysis(analysis)
            return
        self._wait_for_analysis()

    @property
    def is_waiting(self) -> bool:
        return self._analysis_after_id is not None

    def _on_launch_failed(self, token: int, exc: Exception) -> None:
        from .services.analysis_service import AnalysisStatus

        if token != self._token or self._closed:
            return
        analysis = self._get_analysis()
        if analysis is not None and (
            analysis.status is AnalysisStatus.BUILDING
            or analysis.generation != self._program_generation
        ):
            # The launch read files on disk while a rebuild rewrote them, which gives partial
            # imports or a missing run.py. The generation check catches a rebuild that already
            # finished. Wait and relaunch instead of reporting that as a real failure.
            self._wait_for_analysis()
            return
        self._status = SimStatus.FAILED
        self._error = f"the simulation could not start: {exc}"
        self._error_detail = None
        self._message(f"The simulation could not start: {exc}", "error")
        self._emit("status")

    def _update_state(self, **changes: Any) -> None:
        self._state = replace(self._state, **changes)
        self._emit("desired")
        self._schedule_save()

    def _drop_failed_forces(self, token: int, failed: list[str]) -> None:
        if token != self._token:
            return  # That simulation is gone. The next one tries again.
        forces = {a: v for a, v in self._state.forces.items() if a not in failed}
        self._update_state(forces=forces)
        self._message(
            f"Could not restore forces on {', '.join(failed)}. They were released.", "error"
        )

    def _input_patches(self) -> dict[str, PlcValue]:
        patches: dict[str, PlcValue] = {}
        for address, on in self._state.switches.items():
            if address not in self._state.momentary:
                patches[address] = bool(on)
        for address in self._pressed:
            patches[address] = True
        patches.update(self._state.analog)
        return patches

    def _drop_failed_links(self, token: int, failed: list[tuple[str, str]]) -> None:
        """Remove the bench links that the simulation refused, and say why.

        pyrung keeps a link that no rung uses yet, so a refusal means that the link is wrong.
        """
        if token != self._token:
            return
        links = dict(self._state.links)
        for address, _reason in failed:
            links.pop(address, None)
        self._update_state(links=links)
        for address, reason in failed:
            self._message(
                f"Could not restore the bench link on {address}: {reason}. ClickNick removed it "
                "from the simulator settings.",
                "error",
            )

    def _wired(self, row: Mapping[str, Any]) -> WiredLink:
        """Return a row of pyrung's link listing with CLICK addresses for its ends.

        A row gives its feedback's CLICK address in ``address``. A row that waits gives its
        enable as a CLICK address, and a row that runs gives it as a tag name.
        """
        enable = row.get("enable")
        return WiredLink(
            feedback=self.to_address(str(row.get("address") or row.get("feedback", ""))),
            enable=None if row.get("cut") or enable is None else self.to_address(str(enable)),
            source="project" if row.get("source") == "project" else "bench",
            trigger=row.get("trigger"),
            response=response_from_dap(row),
            active=bool(row.get("active")),
            pending=bool(row.get("pending")),
            enabled=row.get("enabled", True) is not False,
        )

    def _on_links(self, token: int, body: Mapping[str, Any], *, sync: bool, edits: int) -> None:
        """Store the simulation's links for display.

        From the first listing with *sync* set, also copy the bench links into the user's
        settings. The settings then follow changes made elsewhere, such as in the Console.

        *edits* is the count of the user's link changes when the listing was asked for. If the
        user changed a link since, the listing may predate that change. The rows are then only
        shown, and the next frame asks for the links again.
        """
        if token != self._token or self._dap is None:
            return
        rows = tuple(
            self._wired(row) for row in body.get("links") or () if isinstance(row, Mapping)
        )
        self._link_rows = rows
        if edits != self._links_edits:
            self._links_refetch = True
            self._emit("desired")
            return
        if sync:
            self._links_synced = True
            revision = body.get("revision")
            self._links_revision_seen = revision if isinstance(revision, int) else None
        if self._links_synced:
            # Copy only the bench links between CLICK addresses. A link on a tag with no CLICK
            # address is not one that the user chose. pyrung lists a link that waits too.
            adopted = {
                row.feedback: BenchLink(row.enable, row.trigger, row.response, row.enabled)
                for row in rows
                if row.source == "bench"
                and normalize_address(row.feedback) == row.feedback
                and (row.enable is None or normalize_address(row.enable) == row.enable)
            }
            bench = body.get("bench") is not False
            if adopted != dict(self._state.links) or bench != self._state.bench_wiring:
                self._update_state(links=adopted, bench_wiring=bench)
                return
        self._emit("desired")

    def _refetch_links(self, token: int) -> None:
        if token == self._token:
            self._links_refetch = True  # The listing went unanswered, so the next frame asks again.

    # ------------------------------------------------------------------
    # Bench links
    # ------------------------------------------------------------------

    def _fetch_links(self, dap: Any, token: int, *, sync: bool = False) -> None:
        """Read the links back after any queued actions. Any thread may call this."""
        # A link change that comes after this point sends its job after the listing.
        edits = self._links_edits

        def job() -> None:
            if token != self._token:
                return  # The simulation stopped, and the stop waits behind this job.
            try:
                body = dict(dap.list_links())
            except Exception as exc:
                if _unavailable(exc):
                    self._post(lambda: self._refetch_links(token))
                return
            self._post(lambda: self._on_links(token, body, sync=sync, edits=edits))

        self._run_serial(job)

    def _reapply(self, dap: Any) -> None:
        """Bring a fresh simulation back to the switches, values, forces and links the user chose.

        Call this only after a launch. A write keeps the same process, and pyrung's planned
        reload moves the forces and links that pyrung already holds (:meth:`_write_program`).
        """
        forces = dict(self._state.forces)
        # pyrung keeps a link that no rung uses yet, and lists it as waiting.
        links = dict(self._state.links)
        bench_wiring = self._state.bench_wiring
        position = self._desired_position
        patches = self._input_patches()
        token = self._token

        # A refusal drops the entry. A simulation that stopped or never answered did not refuse,
        # so the entry stays and the rest is still sent.
        def job() -> None:
            unanswered: list[str] = []
            problems: list[str] = []

            def refusal(what: str, request: Callable[[], object]) -> str | None:
                """Send *request* and return why it was refused, or None.

                If the simulation did not answer, add *what* to the unanswered list.
                """
                try:
                    request()
                except Exception as exc:
                    if not _unavailable(exc):
                        return str(exc)
                    if what not in unanswered:
                        unanswered.append(what)
                return None

            failed_links: list[tuple[str, str]] = []
            for address, link in links.items():
                what = f"the bench link on {address}"
                reason = refusal(what, partial(_send_link, dap, address, link))
                if reason is None and not link.enabled:
                    reason = refusal(what, partial(dap.console, f"links disable {address}"))
                if reason is not None:
                    failed_links.append((address, reason))
            if failed_links:
                self._post(lambda: self._drop_failed_links(token, failed_links))
            if not bench_wiring:
                reason = refusal("bench wiring off", partial(dap.console, "links bench off"))
                if reason is not None:
                    problems.append(
                        f"The simulation refused to stop applying bench links: {reason}."
                    )
            self._fetch_links(dap, token, sync=True)
            # Launched with keepForcesOnRun, so forces set in STOP survive into RUN.
            failed = [
                address
                for address, value in forces.items()
                if refusal(
                    f"the force on {address}", partial(dap.console, _force_line(address, value))
                )
                is not None
            ]
            if failed:
                self._post(lambda: self._drop_failed_forces(token, failed))
            if position != "stop":
                reason = refusal("the switch position", partial(_enter_run, dap, patches))
                if reason is None and position == "run":
                    # Nothing waits for continue, so this sees no refusal of it.
                    reason = refusal("the switch position", partial(_continue, dap))
                if reason is not None:
                    problems.append(f"The simulation refused the switch position: {reason}.")
            if unanswered:
                problems.append(
                    f"The simulation did not answer for {', '.join(unanswered)}. ClickNick keeps "
                    "them in your settings."
                )
            if problems:
                raise RuntimeError(" ".join(problems))

        self._submit(job, "Restoring simulator settings")

    # ------------------------------------------------------------------
    # Modbus
    # ------------------------------------------------------------------

    def _poll_modbus_info(self) -> None:
        self._modbus_info_after_id = None
        dap = self._dap
        if dap is None:
            return
        token = self._token
        if self._scanning:
            # pyrung answers nothing until the scans end, so ask again later.
            self._on_modbus_info(token, None)
            return

        def job() -> None:
            info: dict[str, Any] | None
            try:
                info = dict(dap.modbus_info())
            except Exception as exc:
                # A Step or Run for that started after this request keeps pyrung from
                # answering it. That says nothing about the Modbus server.
                info = None if self._scanning else {"running": False, "error": str(exc)}
            self._post(lambda: self._on_modbus_info(token, info))

        self._run_background(job, "sim-modbus-info")

    def _report_died(self, detail: str | None) -> None:
        self._stop_dap(died=True)
        self._status = SimStatus.FAILED
        self._error = "the simulation stopped unexpectedly."
        self._error_detail = detail
        self._message("The simulation stopped unexpectedly.", "error")
        self._emit("status")

    def _on_launched(
        self,
        token: int,
        dap: Any,
        source: PlcSourceWatch | None,
        stops: _StopsReading,
    ) -> None:
        if token != self._token or self._closed or not self._enabled:
            self._run_background(dap.terminate, "sim-dap-stop")
            return
        if token == self._died_token or getattr(dap.state, "value", dap.state) == "error":
            # The process exited after answering launch, before this ran.
            self._run_background(dap.terminate, "sim-dap-stop")
            self._report_died(getattr(dap, "stderr_text", "") or None)
            return
        self._dap = dap
        self._program_source = source
        self._forces_baseline = None
        self._modbus_info = {}
        # Say in the transcript that it worked, so a "Retrying..." line does not trail off.
        self._message("OK - simulation ready.", "progress")
        # A launch names the stops even if the program it replaced stopped at the same rungs
        self._program_stops = ()
        self._adopt_stops(stops)
        self._set_status(SimStatus.READY)
        self._clear_refusal()
        if self._plc_data_warning is not None:
            self._set_notice(self._plc_data_warning, "error")
            self._plc_data_warning = None
        self._check_program()
        self._reapply(dap)
        self._modbus_info_after_id = self._scheduler.after(0, self._poll_modbus_info)

    def _on_dap_died(self, token: int) -> None:
        if token != self._token:
            return
        dap = self._dap
        if dap is None:
            self._died_token = token  # Still starting. _on_launched reports the death.
            return
        self._report_died(getattr(dap, "stderr_text", "") or None)

    def _adopt_forces(self, actual: dict[str, PlcValue]) -> None:
        """Follow forces changed elsewhere (the Console, `pyrung live`).

        Compare each frame with the previous one. The first frame of a fresh simulation only
        sets the baseline. The session's own requests are already in the desired forces, so
        they change nothing.
        """
        baseline = self._forces_baseline
        self._forces_baseline = actual
        if baseline is None:
            return
        missing = object()
        added = {a: v for a, v in actual.items() if baseline.get(a, missing) != v}
        removed = [a for a in baseline if a not in actual]
        if not added and not removed:
            return
        forces = dict(self._state.forces)
        forces.update(added)
        for address in removed:
            forces.pop(address, None)
        if forces != dict(self._state.forces):
            self._update_state(forces=forces)

    def _on_frame(self, token: int) -> None:
        self._frame_posted = False
        dap = self._dap
        if token != self._token or dap is None:
            return
        if dap.speed is not None:
            self._speed = dap.speed
        self._links_pending = {self.to_address(k): ms for k, ms in dap.links_pending.items()}
        if self._writing:
            # A write is in flight, and the tag names change when its answer arrives. Until
            # then, only redraw. Do not read the switch position or forces from this frame.
            self._emit("frame")
            return
        if self._examine_build():  # Compare the build before the views read program_change.
            self._check_program()
        # Others can drive the simulation too, such as the Console or an agent through
        # `pyrung live`. The session takes the mode, pacing and forces from each frame, so it
        # shows the result of the most recent command from anyone.
        if not self._position_held:
            self._desired_position = self.switch_position
        # A force that waits for a rung is still the user's force, so it counts too.
        self._adopt_forces(self._addressed({**dap.waiting_forces, **dap.forces}))
        revision = dap.links_revision
        if self._links_refetch or (self._links_synced and revision != self._links_revision_seen):
            self._links_refetch = False
            if self._links_synced:
                self._links_revision_seen = revision
            self._fetch_links(dap, token, sync=not self._links_synced)
        self._emit("frame")

    # ------------------------------------------------------------------
    # Frames from the simulation
    # ------------------------------------------------------------------

    def _on_frame_bg(self, token: int) -> None:
        # A frame can arrive every scan. Collapse them into one UI update.
        if self._frame_posted:
            return
        self._frame_posted = True
        self._post(lambda: self._on_frame(token))

    def _on_dap_state_bg(self, token: int, state: Any, _error: Exception | None) -> None:
        if getattr(state, "value", state) == "error":
            self._post(lambda: self._on_dap_died(token))
        else:
            self._on_frame_bg(token)

    def start(self) -> None:
        """Launch the simulation from the current program analysis."""
        from .services.analysis_service import AnalysisStatus

        if self._closed or not self._enabled:
            return
        self._stop_dap()
        self._cancel(self._analysis_after_id)
        self._analysis_after_id = None

        analysis = self._get_analysis()
        if analysis is not None:
            # A build rewrites the generated project in place. While one runs, the folder on disk
            # is partial, whatever the previous result still says. Wait for the build before
            # touching any of it.
            if analysis.status is AnalysisStatus.BUILDING:
                self._wait_for_analysis()
                return
            # Remember the generation, so a failure can tell "the project was rewritten under the
            # launch" from "this project genuinely does not run". It also lets the next CLICK
            # save (a new generation) be offered.
            self._program_generation = analysis.generation
            self._program_saves = self._save_count()
            if analysis.status is not AnalysisStatus.FAILED and not analysis.is_available:
                self._wait_for_analysis()
                return
        # Open editors may still use a cached graph from an earlier build. The simulation must
        # use a successful conversion of the current CLICK program.
        problem = self._workspace_problem(analysis)
        if problem is not None:
            self._fail(*problem)
            return
        plc_data = self._plc_data_path
        if plc_data is not None and self._plc_data_changed():
            # The watch tick reads a changed file only while a simulation runs. Read it here, so
            # that the switches come from it and the next watch tick does not restart.
            self._adopt_snapshot(plc_data)
        assert analysis is not None and analysis.project_dir is not None
        project_dir = analysis.project_dir

        # The process runs this program, under these tag names, until the next launch or write.
        self._program_names = (analysis.project_tag_to_addr_key, analysis.project_addr_key_to_tag)
        self._program_dir = project_dir
        self._token += 1
        token = self._token
        self._set_status(SimStatus.STARTING)
        self.refresh_layout(force=True)

        snapshot_path = self._plc_data_path
        modbus = {"host": MODBUS_HOST, "port": self._state.modbus_port}
        speed = self._speed

        def launch() -> None:
            # The process that stopped holds the Modbus port until it ends.
            self._wait_for_stop()
            # A Turn Off, a close or another Restart during the wait makes this launch stale. A
            # stale launch would start a second process on the same Modbus port.
            if token != self._token or self._closed:
                return
            # Snapshot the source before pyrung imports it. An edit made while pyrung starts then
            # counts as a change.
            source = _watch_source(project_dir)
            stops = _StopsRead(self._stops_reader, project_dir)
            # A failure here must end the launch too, or the status stays STARTING
            try:
                dap = self._dap_factory(
                    on_state=lambda state, error: self._on_dap_state_bg(token, state, error),
                    on_scan=lambda _scan: self._on_frame_bg(token),
                    on_frame=lambda: self._on_frame_bg(token),
                )
                dap.launch(
                    project_dir,
                    snapshot_path=snapshot_path,
                    session_name=self._session_name,
                    modbus=modbus,
                    speed=speed,
                    start_mode="stop",
                    keep_forces_on_run=True,
                )
            except Exception as exc:
                self._post(lambda error=exc: self._on_launch_failed(token, error))
                return
            read = stops.result()
            if not self._post(lambda: self._on_launched(token, dap, source, read)):
                dap.terminate()  # The session closed while it started. Nobody else will stop it.

        self._run_background(launch, "sim-dap-launch")

    def retry(self) -> None:
        """Rebuild the analysis (if possible) and launch again."""
        self._waited_ms = 0
        self._message("Retrying...", "progress")
        if self._on_retry_analysis is not None:
            try:
                self._on_retry_analysis()
            except Exception as exc:
                self._message(f"Could not start the workspace build: {exc}", "error")
        if self._enabled:
            self.start()
        else:
            self.turn_on()

    def restart(self) -> None:
        """Start over on what the workspace holds now (CLICK's last save and any edits).

        The new process starts from power-on values (or the PLC data file). It keeps the user's
        mode, switches, forces and bench links by address. If the workspace cannot start a
        simulation, Restart does not stop the running one. It says why, and the simulation runs
        on.
        """
        from .services.analysis_service import AnalysisStatus

        if not self._enabled or self._closed:
            return
        if self._writing:
            self._message("Cannot restart while the program is being written.", "error")
            return
        if self._dap is not None:
            analysis = self._get_analysis()
            if analysis is not None and analysis.status is AnalysisStatus.BUILDING:
                reason = "CLICK's save is still being converted. Restart once it is done."
            else:
                problem = self._workspace_problem(analysis)
                reason = problem[0] if problem is not None else None
            if reason is not None:
                self._refuse(
                    f"Cannot restart the simulation: {reason}\n"
                    "The simulation still runs the previous program."
                )
                return
        self.relaunch()

    def relaunch(self) -> None:
        """Launch again if the simulation is on, after the workspace moved.

        Wait for a build to finish first.
        """
        if self._enabled and not self._closed:
            self._waited_ms = 0
            self.start()

    # ------------------------------------------------------------------
    # Writing a changed program, as to a CLICK
    # ------------------------------------------------------------------

    @property
    def console_busy(self) -> bool:
        """Return True while a Console command is in flight (:meth:`run_console_command`)."""
        return self._console_commands > 0

    @property
    def writing(self) -> bool:
        """Return True from a write's request until pyrung answers. The Console waits meanwhile."""
        return self._writing

    def _end_console_command(self, finish: Callable[[], None] | None) -> None:
        self._console_commands -= 1
        if not self._console_commands:
            self._emit("desired")
        if finish is not None:
            finish()

    def run_console_command(self, run: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """Run a Console command: *run* on a worker thread, then *done* with its result.

        The command is in flight from now until *run* returns, whether or not the panel that
        sent it is still open. The session offers no write meanwhile. *done* runs on the UI
        thread, after the session lowers its count of commands in flight. If *run* raises,
        *done* is not called.
        """
        self._console_commands += 1
        if self._console_commands == 1:
            self._emit("desired")

        def worker() -> None:
            finish: Callable[[], None] | None = None
            try:
                result = run()
                finish = partial(done, result)
            finally:
                self._post(partial(self._end_console_command, finish))

        self._run_background(worker, "console-cmd")

    def _adopt_listing(self, listing: _Listing) -> None:
        """Set the user's forces, bench links and bench wiring to those in *listing*.

        After a write that went through, *listing* holds what pyrung placed on the new program.
        After a write that pyrung refused, it holds what pyrung had before the write. Both are
        keyed by CLICK address, and both hold the forces and links that wait.
        """
        state = self._state
        links = dict(listing.links)
        if (
            dict(listing.forces) != dict(state.forces)
            or links != dict(state.links)
            or listing.bench_wiring != state.bench_wiring
        ):
            self._update_state(
                forces=dict(listing.forces),
                links=links,
                bench_wiring=listing.bench_wiring,
            )
        # Compare later frames with this listing, by address.
        self._forces_baseline = dict(listing.forces)
        if listing.problems:
            self._message("The program was written. " + " ".join(listing.problems), "error")

    def _on_written(
        self,
        token: int,
        summary: str,
        target: _WriteTarget,
        source: PlcSourceWatch | None,
        listing: _Listing,
        stops: _StopsReading,
    ) -> None:
        from .services.analysis_service import AnalysisStatus

        dap = self._dap
        if token != self._token or dap is None:
            return  # The process was replaced meanwhile, and the new one has its own names.
        self._writing = False
        self._write_error = None
        self._write_unread = False
        self._position_held = False
        self._clear_refusal()
        # Adopt the forces and links where the write placed them, by CLICK address. Do it before
        # the tag names switch.
        self._adopt_listing(listing)
        if summary:
            self._message(summary)
        analysis = self._get_analysis()
        if (
            analysis is None
            or analysis.generation != target.generation
            or analysis.status is AnalysisStatus.BUILDING
        ):
            # A build rewrote the workspace during the reload, so it is unknown which files
            # pyrung read. Keep the old names and offer the change again. Until the next write
            # or launch, do not record any build as the running program.
            self._program_source = None
            self._message(
                "The workspace was rebuilt while the program was written, so ClickNick "
                "cannot tell which files the simulation read. Write the program again when "
                "the build finishes.",
                "error",
            )
        else:
            self._program_names = target.names
            self._program_generation = target.generation
            self._program_saves = target.saves
            self._program_source = source
            self._source_changed = False
            self._message("OK - the simulation runs the new program.", "progress")
            if self._adopt_stops(stops):
                self._emit("desired")
            if listing.carried:
                self._set_notice(listing.carried)
        # Read the links back with the tag names that apply after the write. In a reload,
        # pyrung drops a bench link that the new program declares with the same wiring, a
        # bench cut whose declared link is gone, and a bench link that does not fit the new
        # program. Reading its listing back makes the user's links the ones that it kept.
        self._links_synced = False
        self._links_refetch = False
        self._fetch_links(dap, token, sync=True)
        self._check_program()
        self._restart_if_due()

    def _on_write_failed(
        self,
        token: int,
        text: str,
        listing: _Listing | None,
        *,
        known: bool = True,
        released: tuple[str, ...] = (),
        reloaded: bool = False,
    ) -> None:
        """Handle a failed write.

        If *known* is False, pyrung never answered, so nobody knows which program the
        simulation runs.

        *released* names what the reload's plan releases.

        If *reloaded* is True, pyrung took the new program, but the write failed while
        ClickNick read pyrung's answer. So ClickNick does not know where the forces and links
        went, or whether the switch position was sent again.
        """
        dap = self._dap
        if token != self._token or dap is None:
            return
        self._writing = False
        self._write_unread = reloaded
        if reloaded:
            # Restart starts in the position that the user had.
            self._position_held = True
        if not known:
            text = (
                f"{text}. ClickNick cannot tell which program the simulation runs, and it may be "
                "paused"
            )
            if released:
                text = (
                    f"{text}. If the simulation runs the new program, it released "
                    f"{', '.join(released)}"
                )
            # Frames may show it paused. Restart starts in the position that the user had.
            self._position_held = True
        self._write_error = text
        if listing is not None:
            self._adopt_listing(listing)
        else:
            self._forces_baseline = None
        if reloaded:
            self._message(
                "The simulation runs the new program, but ClickNick could not read where the "
                f"forces and links went: {text}. Click Restart to start the simulation again "
                "with your forces and links.",
                "error",
            )
        else:
            still = " The simulation still runs the previous one." if known else ""
            self._message(f"Writing the program failed: {text}.{still}", "error")
        self._links_synced = False
        self._links_refetch = False
        self._fetch_links(dap, token, sync=True)
        self._check_program()
        self._restart_if_due()

    def _write_refusal(self) -> str | None:
        """Return why the workspace's program cannot be written to the simulation, or None."""
        from .services.analysis_service import AnalysisStatus

        analysis = self._get_analysis()
        if analysis is not None and analysis.status is AnalysisStatus.BUILDING:
            return "CLICK's save is still being converted. Write it once it is done."
        problem = self._workspace_problem(analysis)
        if problem is not None:
            return problem[0]
        assert analysis is not None
        if analysis.project_dir != self._program_dir:
            return "the workspace is in another folder now. Restart runs it from there."
        return None

    @staticmethod
    def _listing_as_set(
        forced: ForceListing,
        rows: Mapping[str, Mapping[str, Any]],
        bench_wiring: bool,
        names: tuple[Mapping[str, int], Mapping[int, str]],
    ) -> _Listing:
        """Return pyrung's listing keyed by CLICK address, with the names of the program it runs.

        The forces and the links include the ones that wait for a rung. A row that waits gives
        its feedback's address in ``address`` and its enable as a CLICK address.
        """
        forces: dict[str, PlcValue] = {}
        for key, value in forced.waiting.items():
            address = normalize_address(key) or address_of(key, names)
            if address is not None:
                forces[address] = value
        for name, value in forced.forces.items():
            address = address_of(name, names)
            if address is not None:
                forces[address] = value
        links: dict[str, BenchLink] = {}
        for fb, row in rows.items():
            address = normalize_address(str(row.get("address") or "")) or address_of(fb, names)
            enable = _link_enable(row)
            enable_at = (
                None if enable is None else address_of(enable, names) or normalize_address(enable)
            )
            if address is not None and (enable is None or enable_at is not None):
                links[address] = _bench_link(row, enable_at)
        return _Listing(forces, links, bench_wiring)

    def _write_program(self, how: Literal["keep", "stop"], *, echo: bool = True) -> None:
        """Reload the workspace's program in the running process, without a relaunch.

        This is one job on the action worker, and the Console waits for it. The job reads the
        forces and bench links that pyrung holds and plans where each one goes under the new
        tag names (:func:`plan_carry`). It sends the plan as JSON in a ``reload`` console line,
        and echoes that line when *echo* is set. The reload pauses the scan if it was running,
        keeps the mode, and moves each force and link as planned. Then the job puts the switch
        position back, so the simulation scans as it did before. The forces and links that
        pyrung reports it placed become the user's. If pyrung refuses the reload, nothing
        changes in pyrung. The old program runs on, and Restart is offered.

        pyrung keeps a force that waits for a rung on its address, and the plan leaves it out.
        pyrung applies it if a rung of the new program uses the address. A force whose tag the
        new program does not use waits at its address too. ``carried`` lists both kinds.
        Bench links and cuts wait in the same way, on their feedback's address.
        """
        dap = self._dap
        if not self.is_ready or dap is None:
            self._message(
                "Cannot write the program, because the simulation is not running. Start the "
                "simulation first.",
                "error",
            )
            return
        if self._writing:
            self._message(
                "The program is already being written to the simulation. Wait for that write "
                "to finish.",
                "error",
            )
            return
        if self._console_commands:
            self._message("Cannot write the program while a Console command runs.", "error")
            return
        if self._recording is not None:
            # pyrung refuses a reload while it records.
            self._message(
                "Cannot write the program while a recording runs. Stop the recording first.",
                "error",
            )
            return
        reason = self._write_refusal()
        if reason is not None:
            self._refuse(
                f"Cannot write the program: {reason}\n"
                "The simulation still runs the previous program."
            )
            return
        analysis = self._get_analysis()
        assert analysis is not None and self._program_dir is not None
        old_names = self._tag_maps()
        old = (dict(old_names[0]), dict(old_names[1]))
        target = _WriteTarget(
            analysis.generation,
            (dict(analysis.project_tag_to_addr_key), dict(analysis.project_addr_key_to_tag)),
            self._save_count(),
        )
        analog = self._analog_channels()
        project_dir = self._program_dir
        position = self._desired_position
        patches = self._input_patches()
        token = self._token
        earlier = self._stops_reading
        self._writing = True
        self._message("Writing the program to the simulation...", "progress")
        self._emit("desired")
        # True once pyrung has answered the reload. A failure after that leaves the new program
        # running.
        reloaded = False

        def write() -> None:
            nonlocal reloaded
            source = _watch_source(project_dir)
            stops = _StopsRead(self._stops_reader, project_dir, earlier)
            problems: list[str] = []
            unanswered: list[str] = []

            def refusal(what: str, request: Callable[[], object]) -> str | None:
                """Send *request* and return why it was refused, or None.

                If the simulation did not answer, add *what* to the unanswered list.
                """
                try:
                    request()
                except Exception as exc:
                    if not _unavailable(exc):
                        return str(exc)
                    if what not in unanswered:
                        unanswered.append(what)
                return None

            try:
                forced = dap.list_forces()
                listed = dict(dap.list_links())
            except Exception as exc:
                text = str(exc)
                self._post(lambda: self._on_write_failed(token, text, None))
                return

            # Use pyrung's listing, not ClickNick's copy, because the Console may have changed it.
            rows = {
                str(row.get("feedback", "")): row
                for row in listed.get("links") or ()
                if isinstance(row, Mapping) and row.get("source") == "bench"
            }
            # The plan covers only the links that run. pyrung keeps each waiting link on its
            # feedback's address.
            enables = {
                name: _link_enable(row)
                for name, row in rows.items()
                if row.get("waiting") is not True
            }
            declared = [
                str(row.get("feedback", ""))
                for row in listed.get("links") or ()
                if isinstance(row, Mapping) and row.get("source") == "project" and row.get("active")
            ]
            linked = linked_feedbacks(project_dir / "csv")
            # The plan covers only the forces that hold. pyrung keeps each waiting force on its
            # address.
            plan = plan_carry(old, target.names, forced.forces, enables, analog, declared, linked)
            bench_wiring = listed.get("bench") is not False
            line = _reload_line(plan.as_dap())
            if echo:
                self._post(partial(self._echo_for, token, line))
            try:
                body = dap.console(line, timeout=60.0)
            except Exception as exc:
                error = str(exc)
                if _unavailable(exc):
                    # No answer, so it is unknown which program runs and which names apply.
                    # Send nothing by name. Restart starts over.
                    released = tuple(
                        [f"the force on {name}" for name, new in plan.forces.items() if new is None]
                        + [
                            f"the bench link on {fb}"
                            for fb, new in plan.links.items()
                            if new is None
                        ]
                    )
                    self._post(
                        partial(
                            self._on_write_failed,
                            token,
                            error,
                            None,
                            known=False,
                            released=released,
                        )
                    )
                    return
                # The simulation refused, so nothing changed. It may have paused if it was
                # running, so continue it if the switch is at RUN.
                if position == "run":
                    refusal("the switch position", partial(_continue, dap))
                listing = self._listing_as_set(forced, rows, bench_wiring, old)
                self._post(lambda: self._on_write_failed(token, error, listing))
                return
            reloaded = True

            reason = None
            if how == "stop":
                # STOP -> RUN on the new program keeps retentive values and clears the rest.
                # Forces stay too, because the launch set keepForcesOnRun.
                reason = refusal("STOP", partial(dap.console, _mode_line("stop")))
                if reason is None:
                    reason = refusal("the switch position", partial(_enter_run, dap, patches))
            elif position != "stop" and patches:
                # Send the inputs again. An input whose tag was renamed lost its value under the
                # old name.
                reason = refusal("the switch position", partial(_patch_inputs, dap, patches))
            if reason is None and position == "run":
                reason = refusal("the switch position", partial(_continue, dap))
            if reason is not None:
                problems.append(f"The simulation refused the switch position: {reason}.")

            carried = [e for e in body.get("carried") or () if isinstance(e, Mapping)]
            names = target.names

            def where(name: object) -> str | None:
                """Return the CLICK address of *name*, a tag of the new program or an address.

                pyrung names the ends of a force or a link that waits by CLICK address. That
                address can have a nickname, so the new program's names do not hold it.
                """
                return address_of(str(name), names) or normalize_address(str(name))

            # Take each force and link that pyrung placed or keeps waiting as the user's, keyed
            # by CLICK address.
            forces: dict[str, PlcValue] = {}
            links: dict[str, BenchLink] = {}
            for entry in carried:
                tag, to = str(entry.get("tag", "")), entry.get("to")
                if to is None:
                    continue  # pyrung released or dropped this entry.
                kind = entry.get("kind")
                # For an entry that waits, "to" can be a name that ClickNick's names do not
                # hold. "new" then gives the address.
                address = address_of(str(to), names) or where(entry.get("new") or "")
                if address is None:
                    continue  # It has no CLICK address, so it is not the user's.
                if kind == "force":
                    # Use pyrung's value. A force can change between the listing and the reload.
                    forces[address] = entry["value"]
                elif kind in ("link", "cut") and tag in rows:
                    enable = entry.get("enable")
                    enable_at = None if enable is None else where(enable)
                    if enable is None or enable_at is not None:
                        links[address] = _bench_link(rows[tag], enable_at)
            if unanswered:
                problems.append(f"The simulation did not answer for {', '.join(unanswered)}.")
            listing = _Listing(forces, links, bench_wiring, tuple(problems), plan.written(carried))
            summary = str(body.get("result") or "")
            read = stops.result()
            self._post(lambda: self._on_written(token, summary, target, source, listing, read))

        def job() -> None:
            if token != self._token:
                return  # The simulation stopped, and the stop waits behind this job.
            # A write that raises must still end, or every later write is refused as one in
            # progress.
            try:
                write()
            except Exception as exc:
                traceback.print_exc()
                text = _error_text(exc)
                self._post(partial(self._on_write_failed, token, text, None, reloaded=reloaded))

        self._run_serial(job)

    def run_time_edit(self) -> None:
        """Write the workspace's program while in RUN, keeping every value, timer and force."""
        if self._write_position == "run":
            self._write_program("keep")

    def stop_and_write(self) -> None:
        """Go to STOP, write the workspace's program and RUN again.

        pyrung's STOP -> RUN keeps retentive values and forces and clears the
        rest, as a CLICK does after a write in STOP.
        """
        if self._write_position == "run":
            self._write_program("stop")

    def write_program(self) -> None:
        """Write the workspace's program in STOP or while stepping; values and mode stay."""
        if self._write_position != "run":
            self._write_program("keep")

    def reload(self) -> None:
        """Do what a Console ``reload`` does: RUN Time Edit in RUN, Write otherwise."""
        self._write_program("keep", echo=False)

    # ------------------------------------------------------------------
    # Recording what the user does
    # ------------------------------------------------------------------

    @property
    def recording(self) -> str | None:
        """The name of the recording that runs in the simulation, or None.

        The Record button and the Console's ``record`` lines set it. A recording that
        ``pyrung live`` starts does not.
        """
        return self._recording

    @property
    def recording_path(self) -> Path | None:
        """The file that Stop recording saves the running recording to, or None.

        The file is in the ``tests/`` folder of the durable workspace that the recording
        started in, where the workspace's pytest replays it. The pairing may change while the
        recording runs, and the recording still goes with the program that it ran. No file
        has its name yet (:func:`free_recording_path`). None while nothing records, or when
        the recording started without a durable workspace.
        """
        workspace = self._recording_dir
        if self._recording is None or workspace is None:
            return None
        return free_recording_path(workspace, self._recording)

    @property
    def project_saved(self) -> bool:
        """True when CLICK has saved the project, so that its Project.ini exists."""
        path = self._get_project_ini()
        return path is not None and path.is_file()

    def recording_refusal(self) -> str | None:
        """Return why a recording cannot start, or None if it can.

        A recording goes in the durable workspace, which a build never deletes. A project that
        CLICK never saved has no Project.ini, and Workspace setup needs one.
        """
        if self.workspace_dir is not None:
            return None
        if not self.project_saved:
            return (
                "Save the project in CLICK first. ClickNick keeps recordings in the PLC's "
                "workspace, and Workspace setup needs a project that CLICK has saved."
            )
        return (
            "Set up a workspace for this PLC first (Workspace > View/Setup Workspace...). "
            "ClickNick keeps recordings in the workspace's tests folder."
        )

    def _record_line(
        self,
        line: str,
        what: str,
        answered: Callable[[str], None],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        """Send the ``record`` console *line* on the action worker, and echo it.

        *answered* runs on the UI thread with pyrung's text. A refusal is reported as
        :meth:`_submit` reports it. The worker sends the line even if the simulation stops
        first, before the save that the stop queues (:meth:`_stop_dap`). So a recording that
        the user starts or saves just before a Restart is saved, or a message says why not.
        """
        dap = self._dap
        if not self.is_ready or dap is None:
            self._message(f"{what} failed: the simulation is not running.", "error")
            return

        def job() -> None:
            body = dap.console(line)
            text = str(body.get("result") or "")
            self._post(partial(answered, text))

        self._echo(line)
        self._submit(job, what, on_error, keep=True)

    def _show_saved(self) -> Callable[[str], None]:
        """Return a function that shows pyrung's answer to a save that is asked for now.

        The answer becomes the notice, unless the notice changes before the answer comes. Then
        the answer is only a message, so that it does not replace a newer notice.
        """
        notices = self._notices

        def show(text: str) -> None:
            if self._notices == notices:
                self._set_notice(text, "output")
            else:
                self._message(text, "output")

        return show

    def start_recording(self) -> None:
        """Start a recording in pyrung of what the user does, on the panel and in the Console.

        pyrung records the console lines that it gets from the panel and the Console, and the
        scans between them. Its recording starts with lines that set the mode, the tag values,
        the forces and the bench links as they are now, so a replay starts from them too.

        A project without a durable workspace gets an error message, and nothing records
        (:meth:`recording_refusal`).
        """
        if self._recording is not None or not self.is_ready:
            return
        refusal = self.recording_refusal()
        if refusal is not None:
            self._message(refusal, "error")
            return
        if self._writing:
            self._message(
                "Cannot start a recording while the program is being written. Start it once "
                "the write is done.",
                "error",
            )
            return

        def refused(_text: str) -> None:
            self._recording = None
            self._emit("desired")

        # The window shows the recording at once, so a second click stops it.
        self._recording = RECORDING_NAME
        self._recording_dir = self.workspace_dir
        self._emit("desired")
        self._record_line(
            f"record {RECORDING_NAME}", "Starting the recording", self._message, refused
        )

    def stop_recording(self) -> None:
        """Stop the recording and save it to :attr:`recording_path`.

        ``record save`` stops the recording and writes it in one line. pyrung's answer names
        the file and says what a replay cannot restore. The answer becomes the notice. If
        pyrung refuses, nothing records, so the session shows no recording either way. If the
        recording started without a durable workspace, the session sends ``record stop`` and
        shows pyrung's answer.
        """
        if self._recording is None:
            return
        path = self.recording_path
        self._recording = None
        self._recording_dir = None
        self._emit("desired")
        if path is None:
            self._record_line("record stop", "Stopping the recording", self._message)
            return

        def failed(_text: str) -> None:
            # pyrung stops the recording before it writes the file. It keeps the recording
            # until another one stops, so the user can still save it.
            self._message(
                'To save the recording to another file, type record save "<file>" in the Console.',
                "error",
            )

        # pyrung reads the rest of the line as the path. The quotes keep its spaces, and a
        # Windows path holds no quote.
        self._record_line(
            f'record save "{path}"',
            "Saving the recording",
            self._show_saved(),
            failed,
        )

    def follow_console(self) -> Callable[[str, bool], None]:
        """Return a function that follows a recording that a Console line starts or stops.

        The Console pane calls this as it sends a command, and calls the function with each
        line of the command and whether pyrung accepted it. Any thread may call the function.
        It does nothing once the simulation that runs now has stopped or restarted. pyrung
        starts a recording on ``record <name>``, and stops it on ``record stop`` and
        ``record save``. A recording that the command starts is saved in the workspace that
        is paired now.
        """
        token, workspace = self._token, self.workspace_dir

        def answered(line: str, ok: bool) -> None:
            self._post(lambda: self._on_console_answered(token, workspace, line, ok))

        return answered

    def _on_console_answered(self, token: int, workspace: Path | None, line: str, ok: bool) -> None:
        words = line.split()
        if token != self._token or not ok or len(words) < 2 or words[0].lower() != "record":
            return
        action = words[1]
        if action.lower() in ("stop", "save"):
            self._recording, self._recording_dir = None, None
        else:
            self._recording, self._recording_dir = action, workspace
        self._emit("desired")

    def close(self) -> None:
        """Stop everything and save. The session is unusable afterwards.

        This returns without waiting for pyrung. The app may exit next, so a thread that is
        not a daemon waits for the action worker to save a recording and end the process
        (:meth:`_wait_for_stop`). Python waits for that thread before it exits, for at most
        ``STOP_WAIT_S`` and 3 s for the process to end.
        """
        self._enabled = False
        self._shutdown()
        threading.Thread(target=self._wait_for_stop, name="sim-dap-close", daemon=False).start()
        self._closed = True
        self._worker.close()
        self._listeners.clear()
        # Run what the threads posted before the close. A launch that ended just now posted
        # its process, and _on_launched ends that stale process.
        self._inbox.close()

    def set_plc_data_path(self, path: Path) -> None:
        """Start the simulation from a CLICK data dump.

        Restart the simulation as soon as no write or build is running, and again each time the
        file changes. The switch positions and analog inputs are set from the dump's values.
        Forces stay as they are.
        """
        self._plc_data_path = path
        self._plc_data_mtime = _mtime(path)
        self._plc_data_missing = None
        self._remember_plc_data()
        self._message(f"Loading PLC data: {path}")
        self._adopt_snapshot(path)
        self._restart_when_free()

    def _settings_workspace(self) -> Path | None:
        """Return the durable workspace whose ``simulator.toml`` holds the settings, or None.

        Settings in ``%LOCALAPPDATA%`` return None.
        """
        path = self._state_path
        if path is None or path.parent == (self._app_data_root or app_data_dir()):
            return None
        return path.parent if path == workspace_state_path(path.parent) else None

    def _remember_plc_data(self) -> None:
        """Record in the settings the PLC data file and its modified time when the session read it.

        Only settings in a durable workspace record a file. The settings in
        ``%LOCALAPPDATA%`` do not.
        """
        workspace = self._settings_workspace()
        path = self._plc_data_path
        entry, mtime = None, None
        if workspace is not None and path is not None:
            entry, mtime = plc_data_entry(path, workspace), self._plc_data_mtime
        if (entry, mtime) != (self._state.plc_data, self._state.plc_data_mtime):
            self._state = replace(self._state, plc_data=entry, plc_data_mtime=mtime)
            self._schedule_save()

    def _restore_plc_data(self, loaded: SimulatorState) -> None:
        """Start from the PLC data file that the settings in a durable workspace name.

        Also take from the settings the file's modified time when the session last read it.
        If the file has not changed since, the next start leaves the switches as the user left them.
        If it has changed, the next start sets them from it, as a change seen by the watch
        does. If the file is gone, show :attr:`plc_data_missing` and start without it.
        :meth:`_remember_plc_data` then removes the file from the settings, so the notice
        shows once.
        """
        workspace = self._settings_workspace()
        entry = loaded.plc_data
        if entry is None or workspace is None:
            return
        path = plc_data_path(entry, workspace)
        if path.is_file():
            self._plc_data_path = path
            self._plc_data_mtime = loaded.plc_data_mtime
            return
        self._plc_data_path = None
        self._plc_data_mtime = None
        self._plc_data_missing = (
            "ClickNick could not find the PLC data file that the Simulator loaded last: "
            f"{entry}. The simulation starts from power-on values and the switches that you set."
        )
        self._message(self._plc_data_missing, "progress")

    @property
    def plc_data_missing(self) -> str | None:
        """The notice that the remembered PLC data file is gone, until the user dismisses it."""
        return self._plc_data_missing

    def dismiss_plc_data_missing(self) -> None:
        self._plc_data_missing = None
        self._emit("desired")

    def _on_modbus_connect_failed(self, service: Any, text: str) -> None:
        if service is not self._modbus:
            return
        self._disconnect_modbus()
        self._message(text, "error")

    def _on_modbus_state(self, service: Any, connected: bool) -> None:
        if service is None or service is not self._modbus:
            return
        if connected != self._modbus_connected:
            self._modbus_connected = connected
            self._emit("modbus")

    def _on_modbus_values(self, service: Any) -> None:
        self._values_posted = False
        if service is None or service is not self._modbus:
            return
        self._values = {
            normalize_address(str(k)) or str(k): v for k, v in dict(self._pending_values).items()
        }
        self._emit("values")

    def _poll_addresses(self) -> list[str]:
        found: dict[str, None] = {}
        for _owner, addresses in self._watched.values():
            found.update(dict.fromkeys(addresses))
        return list(found)

    def _connect_modbus(self) -> None:
        port = int(self._modbus_info.get("port") or self._state.modbus_port)
        holder: list[Any] = []

        def on_state(state: Any, _error: Exception | None) -> None:
            connected = getattr(state, "value", state) == "connected"
            self._post(lambda: self._on_modbus_state(holder[0] if holder else None, connected))

        def on_values(values: Mapping[str, PlcValue]) -> None:
            self._pending_values = values
            if not self._values_posted:
                self._values_posted = True
                self._post(lambda: self._on_modbus_values(holder[0] if holder else None))

        service = self._modbus_factory(
            poll_interval_s=MODBUS_POLL_S, on_state=on_state, on_values=on_values
        )
        holder.append(service)
        self._modbus = service
        addresses = self._poll_addresses()

        def job() -> None:
            try:
                service.connect(MODBUS_HOST, port, timeout=2)
                if addresses:
                    service.set_poll_addresses(addresses)
            except Exception as exc:
                text = f"Could not connect to the simulator's Modbus server: {exc}"
                self._post(lambda: self._on_modbus_connect_failed(service, text))
                return
            self._post(lambda: self._on_modbus_state(service, True))

        self._run_serial(job)

    def _on_modbus_info(self, token: int, info: dict[str, Any] | None) -> None:
        """Take the Modbus server's state, or keep the last one when *info* is None."""
        if token != self._token or self._dap is None:
            return
        if info is None:
            info = self._modbus_info
        changed = info != self._modbus_info
        self._modbus_info = info
        if self.modbus_available and self._modbus is None:
            self._connect_modbus()
        if changed:
            self._emit("modbus")
        self._modbus_info_after_id = self._scheduler.after(MODBUS_INFO_MS, self._poll_modbus_info)

    def _update_poll(self) -> None:
        service = self._modbus
        if service is None:
            return
        addresses = self._poll_addresses()

        def job() -> None:
            if addresses:
                service.set_poll_addresses(addresses)
            else:
                service.clear_poll_addresses()

        self._submit(job, "Updating the Modbus poll list")

    def watch(self, owner: object, addresses: Iterable[str]) -> None:
        """Poll *addresses* over Modbus for *owner* until :meth:`unwatch`."""
        self._watched[id(owner)] = (owner, tuple(addresses))
        self._update_poll()

    def unwatch(self, owner: object) -> None:
        if self._watched.pop(id(owner), None) is not None:
            self._update_poll()

    def _write(self, values: dict[str, PlcValue], what: str, *, echo: bool = False) -> None:
        """Patch inputs over DAP, and echo the line if *echo* is set.

        The values go in a ``patch`` line, because pyclickplc's client refuses an X write.
        """
        dap = self._dap
        if dap is None:
            return  # The values are applied when the simulation (re)starts or enters RUN.
        sent = self._targets(values)
        if echo:
            self._echo(_patch_line(sent))
        self._submit(lambda: _patch_inputs(dap, sent), what)

    def set_modbus_port(self, port: int) -> None:
        """Move the simulation's Modbus server to *port*. This relaunches the simulation."""
        if not 1 <= port <= 65535:
            raise ValueError("Port must be between 1 and 65535.")
        if port == self._state.modbus_port:
            return
        self._update_state(modbus_port=port)
        self._restart_when_free()

    # ------------------------------------------------------------------
    # Inputs
    # ------------------------------------------------------------------

    def is_momentary(self, address: str) -> bool:
        return address in self._state.momentary

    def set_momentary(self, address: str, momentary: bool) -> None:
        """Choose whether *address* is a pushbutton (Momentary) or a latching switch."""
        current = set(self._state.momentary)
        if momentary == (address in current):
            return
        switches = dict(self._state.switches)
        if momentary:
            current.add(address)
            was_on = switches.pop(address, False)
            self._update_state(momentary=frozenset(current), switches=switches)
            if was_on:
                self._write({address: False}, f"Writing {address}")
        else:
            current.discard(address)
            if address in self._pressed:
                self._pressed.discard(address)
                self._write({address: False}, f"Writing {address}")
            self._update_state(momentary=frozenset(current))

    def switch_on(self, address: str) -> bool:
        """Return True if the user put the switch on. The PLC may not have seen it yet."""
        if address in self._state.momentary:
            return address in self._pressed
        return bool(self._state.switches.get(address, False))

    def toggle_switch(self, address: str) -> None:
        """Flip a Maintained switch."""
        on = not self.switch_on(address)
        switches = dict(self._state.switches)
        if on:
            switches[address] = True
        else:
            switches.pop(address, None)
        self._update_state(switches=switches)
        self._write({address: on}, f"Writing {address}", echo=True)

    def press_input(self, address: str) -> None:
        """Hold a Momentary switch down."""
        if address in self._pressed:
            return
        self._pressed.add(address)
        self._emit("desired")
        self._write({address: True}, f"Writing {address}")

    def release_input(self, address: str) -> None:
        """Let go of a Momentary switch."""
        if address not in self._pressed:
            return
        self._pressed.discard(address)
        self._emit("desired")
        self._write({address: False}, f"Writing {address}")

    def analog_value(self, address: str) -> float | None:
        return self._state.analog.get(address)

    def set_analog(self, address: str, value: float) -> None:
        """Set an analog input's DF value.

        While a write for *address* waits in the queue, a further change updates the value that
        it sends instead of queueing another write. A dragged slider sends many changes.
        """
        analog = dict(self._state.analog)
        analog[address] = float(value)
        self._update_state(analog=analog)
        # A write that waits in the queue sends this value under the name that it was queued
        # with, so the echo names the point the same way.
        queued = self._analog_queued.get(address)
        target = queued or self._target(address)
        self._echo_settled(address, target)
        if self._dap is None or queued is not None:
            return
        self._analog_queued[address] = target
        dap = self._dap

        def job() -> None:
            # This runs later on the worker. Send the newest value, not the one that queued it.
            self._analog_queued.pop(address, None)
            _patch_inputs(dap, {target: self._state.analog.get(address, float(value))})

        self._submit(job, f"Writing {address}")

    # ------------------------------------------------------------------
    # Forces
    # ------------------------------------------------------------------

    def force(
        self, address: str, value: PlcValue, *, on_error: Callable[[str], None] | None = None
    ) -> None:
        """Override *address* until released. The program cannot change it."""
        previous = self._state.forces.get(address)
        forces = dict(self._state.forces)
        forces[address] = value
        self._update_state(forces=forces)
        dap = self._dap
        if dap is None:
            return

        def undo(text: str) -> None:
            restored = dict(self._state.forces)
            if previous is None:
                restored.pop(address, None)
            else:
                restored[address] = previous
            self._update_state(forces=restored)
            if on_error is not None:
                on_error(text)

        line = _force_line(self._target(address), value)
        token = self._token

        def send() -> None:
            body = dap.console(line)
            if isinstance(body, Mapping) and "waiting" in body:
                # The answer updated dap.waiting_forces. Redraw now, so that the panel does
                # not show the old mark until the next frame.
                self._post(partial(self._emit_for, token, "desired"))

        self._echo(line)
        self._submit(send, f"Forcing {address}", undo)

    def _emit_for(self, token: int, kind: EventKind) -> None:
        """Emit a *kind* event if the simulation that caused it still runs."""
        if token == self._token:
            self._emit(kind)

    def release_force(self, address: str) -> None:
        if address not in self._state.forces:
            return
        forces = dict(self._state.forces)
        forces.pop(address)
        self._update_state(forces=forces)
        dap = self._dap
        if dap is not None:
            line = f"unforce {name_word(self._target(address))}"
            self._send(dap, line, f"Releasing {address}")

    def release_all_forces(self) -> None:
        self._restored_forces = 0
        self._update_state(forces={})
        dap = self._dap
        if dap is not None:
            self._send(dap, "clear_forces", "Releasing all forces")

    def dismiss_restored_forces(self) -> None:
        self._restored_forces = 0
        self._emit("desired")

    def _change_links(
        self,
        links: dict[str, BenchLink],
        job: Callable[[Any], object],
        what: str,
        on_error: Callable[[str], None] | None = None,
        *,
        echo: Sequence[str] = (),
    ) -> None:
        """Record the bench links the user chose, then make the simulation agree with them.

        *job* sends the change. *echo* holds the console lines that *job* sends. They echo when
        the worker sends them, in the order that pyrung gets them. If pyrung refuses a line,
        the change is undone, and *on_error* gets pyrung's reason.
        """
        self._links_edits += 1
        previous = dict(self._state.links)
        changed = [a for a in previous.keys() | links.keys() if previous.get(a) != links.get(a)]
        self._update_state(links=links)
        dap = self._dap
        if dap is None:
            return  # The change is applied when the simulation (re)starts.
        token = self._token

        def undo(text: str) -> None:
            # Undo only this change. Links chosen since then stay.
            restored = dict(self._state.links)
            for address in changed:
                if address in previous:
                    restored[address] = previous[address]
                else:
                    restored.pop(address, None)
            self._update_state(links=restored)
            if on_error is not None:
                on_error(text)

        def run() -> None:
            for line in echo:
                self._post(partial(self._echo_for, token, line))
            job(dap)
            # The answer may have changed dap.waiting_links. Redraw now, so that the panel
            # does not show the old mark until the next frame.
            self._post(partial(self._emit_for, token, "desired"))

        self._submit(run, what, undo)

    def _link_command(self, feedback: str, link: BenchLink) -> str:
        """Return the console line that makes *link*, such as ``link X002 Y001 on_delay=2s``."""
        enable = None if link.enable is None else self._target(link.enable)
        return _link_line(self._target(feedback), enable, link)

    def link(
        self, feedback: str, link: BenchLink, *, on_error: Callable[[str], None] | None = None
    ) -> None:
        """Wire *feedback* on the bench. If ``link.enable`` is None, cut it.

        If no rung in the simulation uses *feedback* or the enable, pyrung keeps the link
        waiting (:attr:`waiting_links`) and runs the program's own wiring on *feedback*. It
        applies a bench link once the simulation runs a program with rungs that use both ends,
        and a cut once the simulation runs a program that links *feedback*.
        """
        link = replace(link, enabled=True)
        links = dict(self._state.links)
        links[feedback] = link
        what = f"{'Cutting the link on' if link.cut else 'Linking'} {feedback}"
        line = self._link_command(feedback, link)
        self._change_links(links, lambda dap: dap.console(line), what, on_error, echo=[line])

    def cut_link(self, feedback: str, *, on_error: Callable[[str], None] | None = None) -> None:
        """Cut the program's link on *feedback*, as if the sensor failed."""
        self.link(feedback, BenchLink(None), on_error=on_error)

    def restore_link(self, feedback: str) -> None:
        """Drop the bench change on *feedback*, going back to what the program declares."""
        if feedback not in self._state.links:
            return
        links = dict(self._state.links)
        links.pop(feedback)
        line = f"restore {name_word(self._target(feedback))}"
        self._change_links(
            links, lambda dap: dap.console(line), f"Restoring the link on {feedback}", echo=[line]
        )

    def set_link_enabled(self, feedback: str, enabled: bool) -> None:
        """Set one bench change aside, or bring it back, without forgetting it."""
        link = self._state.links.get(feedback)
        if link is None or link.enabled == enabled:
            return
        links = dict(self._state.links)
        links[feedback] = replace(link, enabled=enabled)
        line = f"links {'enable' if enabled else 'disable'} {name_word(self._target(feedback))}"
        self._change_links(
            links,
            lambda dap: dap.console(line),
            f"{'Enabling' if enabled else 'Disabling'} the bench link on {feedback}",
            echo=[line],
        )

    def set_bench_wiring(self, on: bool) -> None:
        """Apply the bench changes, or set all of them aside."""
        if on == self._state.bench_wiring:
            return
        self._update_state(bench_wiring=on)
        dap = self._dap
        if dap is not None:
            state = "on" if on else "off"
            self._send(dap, f"links bench {state}", f"Turning bench wiring {state}")

    def discard_bench_links(self) -> None:
        """Drop every bench change."""
        self._restored_links = 0
        # A restore line removes a link that waits too.
        lines = [f"restore {name_word(self._target(a))}" for a in self._state.links]

        def job(dap: Any) -> None:
            for line in lines:
                dap.console(line)

        self._change_links({}, job, "Discarding bench links", echo=lines)

    def dismiss_restored_links(self) -> None:
        self._restored_links = 0
        self._emit("desired")

    def dismiss_notice(self) -> None:
        self._notice, self._notices = None, self._notices + 1
        self._emit("desired")

    # ------------------------------------------------------------------
    # Mode, stepping and speed
    # ------------------------------------------------------------------

    @property
    def switch_position(self) -> SwitchPosition:
        """Return where the CPU's mode switch sits, taken from the latest frame.

        STOP means mode stop. STEP means mode run, not scanning on its own, so scans only
        advance on Step, the Console or an agent. RUN means mode run, free-running.
        """
        if self._writing:
            # A reload pauses scanning, and Stop and Write passes through STOP. Show the user's
            # position until the write is answered, not those passing states.
            return self._desired_position
        if self.mode != "run":
            return "stop"
        return "run" if self.running else "step"

    def set_switch_position(self, position: SwitchPosition) -> None:
        """Move the CPU's mode switch.

        Leaving STOP enters RUN mode with the user's switches, analog values and forces in
        place for scan 1. STEP then waits before that scan.
        """
        dap = self._dap
        if dap is None:
            return
        current = self.switch_position
        if position == current:
            if self._position_held:
                # The switch already shows this position. Make it the user's choice and stop
                # holding the old one.
                self._desired_position = position
                self._position_held = False
                self._emit("desired")
            return
        if not self._state.run_hint_seen:
            self._update_state(run_hint_seen=True)
        self._desired_position = position
        self._position_held = False
        if position == "stop":
            self._send(dap, _mode_line("stop"), "Switching to STOP")
            return
        if current == "stop":
            # Forces are already in place (keepForcesOnRun). The switch and analog values go
            # with the transition, so scan 1 sees them.
            patches = self._targets(self._input_patches())
            token = self._token

            def echo(line: str) -> None:
                self._post(partial(self._echo_for, token, line))

            def enter_run() -> None:
                # Only the worker knows whether pyrung refuses the patches and gets a plain
                # "mode run" too. So it echoes each line of the change as it sends the line.
                _enter_run(dap, patches, echo)
                if position == "run":
                    echo("continue")
                    _continue(dap)

            self._submit(enter_run, f"Switching to {SWITCH_LABELS[position]}")
        elif position == "run":
            self._echo("continue")
            self._submit(partial(_continue, dap), "Switching to RUN")
        else:
            # The console's pause lets the running scan finish, so the PLC stops between
            # scans, as a CLICK does. pyrung refuses it only when nothing runs, and the user
            # should see nothing then.
            label = f"Switching to {SWITCH_LABELS['step']}"
            self._send(dap, "pause", label, wait=False)

    def _send_scans(self, dap: Any, line: str, what: str) -> None:
        """Send a console line that runs scans, and wait for it with no time limit.

        pyrung answers nothing else on the connection until the scans end, so the Modbus info
        is not asked for meanwhile (:meth:`_poll_modbus_info`).
        """

        def job() -> None:
            self._scanning += 1
            try:
                dap.console(line, timeout=None)
            finally:
                self._scanning -= 1

        self._echo(line)
        self._submit(job, what)

    def step(self, count: int = 1) -> None:
        """Advance *count* scans as fast as possible, then wait."""
        dap = self._dap
        if dap is None:
            return
        if count <= 1:
            # Nothing waits for a single step, as for continue and pause.
            self._send(dap, "step", "Stepping", wait=False)
        else:
            self._send_scans(dap, f"step {count}", f"Stepping {count} scans")

    def run_for(self, duration: str) -> None:
        """Scan for *duration* of simulated time (``"500ms"``, ``"2 s"``) or N scans."""
        dap = self._dap
        if dap is not None:
            text = duration.strip()
            self._send_scans(dap, f"run {text}", f"Running for {text}")

    def set_speed(self, speed: float) -> None:
        """Run at *speed* x real time (0 = as fast as possible)."""
        self._speed = float(speed)
        dap = self._dap
        if dap is not None:
            self._send(
                dap, f"speed {_command_value(float(speed)) if speed else 'max'}", "Changing speed"
            )
        self._emit("frame")

    def set_clock(self, when: datetime) -> None:
        """Set the simulated PLC's date and time. The next scan reads them."""
        dap = self._dap
        if dap is not None:
            text = when.isoformat(sep=" ", timespec="seconds")
            self._send(dap, f"rtc {text}", "Setting the PLC's date and time")

    # ------------------------------------------------------------------
    # Hardware layout
    # ------------------------------------------------------------------

    def _used_io(self) -> set[str]:
        analysis = self._get_analysis()
        if analysis is None or not analysis.is_available:
            return set()
        tag_to_key = analysis.tag_to_addr_key
        return io_addresses(
            tag_to_key[tag]
            for tag in analysis.known_tag_names()
            if tag in tag_to_key and not tag.startswith(MODULE_STATUS_PREFIX)
        )

    def _read_uses_clock(self) -> bool:
        """Return True if the workspace's program uses an address of the PLC's date and time.

        While the workspace has no analysis, keep the last answer.
        """
        analysis = self._get_analysis()
        if analysis is None or not analysis.is_available:
            return self._uses_clock
        return any(is_clock_tag(tag) for tag in analysis.known_tag_names())

    def _apply_restore(self, layout: PanelLayout) -> None:
        self._restore_pending = False
        result: RestoreResult = restore_state(
            self._state, analog_inputs=layout.addresses("analog_in"), modules=layout.modules
        )
        changed = result.state != self._state
        self._state = result.state
        if result.dropped:
            lead = (
                "The hardware changed since the last session. " if result.hardware_changed else ""
            )
            self._set_notice(
                f"{lead}ClickNick removed the settings for {', '.join(result.dropped)}, "
                "because no installed analog input has those addresses."
            )
        if changed:
            self._emit("desired")
            self._schedule_save()

    def _restore_when_known(self) -> None:
        """Trim the remembered analog values to the hardware, once ClickNick has read it.

        Until then, every saved setting stays and applies. Only a module assigns a DF to an
        analog input, so the trim waits for a hardware configuration that has a CPU. It does not
        wait for a build. Switches, forces and bench links are never trimmed here.
        """
        layout = self._layout
        if (
            self._restore_pending
            and layout is not None
            and self._layout_error is None
            and layout.has_cpu
        ):
            self._apply_restore(layout)

    def refresh_layout(self, *, force: bool = False) -> None:
        """Re-read the hardware when Project.ini or the program changed."""
        path = self._get_project_ini()
        analysis = self._get_analysis()
        # The generation changes when a build starts, and the status changes when it ends.
        program = (analysis.generation, analysis.status) if analysis is not None else None
        key = (_mtime(path), program)
        if not force and key == self._layout_key:
            return
        self._layout_key = key
        used = self._used_io()
        if path is None or key[0] is None:
            layout = build_panel_layout((), used)
            error = "CLICK's Project.ini was not found. Save the project in CLICK."
        else:
            try:
                layout = self._layout_reader(path, used)
                error = unknown_layout_text(layout)
            except Exception as exc:
                layout = build_panel_layout((), used)
                error = layout_error_text(exc)
        uses_clock = self._read_uses_clock()
        changed = (
            layout != self._layout or error != self._layout_error or uses_clock != self._uses_clock
        )
        self._uses_clock = uses_clock
        self._layout = layout
        self._layout_error = error
        self._restore_when_known()
        if changed:
            self._emit("layout")

    def _is_moved_workspace(self, workspace_dir: Path | None) -> bool:
        """Return True if *workspace_dir* is the current workspace, moved outside ClickNick.

        Only a workspace with a change that could not be saved needs this. Its old folder is
        gone, and the settings file in *workspace_dir* is the one that ClickNick read or wrote
        last.
        """
        old = self._settings_workspace()
        if not self._unsaved or old is None or workspace_dir is None:
            return False
        try:
            if (old / SIDECAR_NAME).is_file():
                return False
        except OSError:  # The old folder's network share is gone, for example
            return False
        held = _file_bytes(workspace_state_path(workspace_dir))
        return held != b"" and held == self._saved_settings

    def set_state_location(
        self, plc_name: str, workspace_dir: Path | None, *, moved: bool = False
    ) -> None:
        """Load the settings of *workspace_dir*, or take these ones into a new workspace.

        A workspace that has settings keeps them. Another workspace with none starts with none.
        If *moved* is True, the folder of the current workspace moved, and its settings with it.
        """
        moved = moved or self._is_moved_workspace(workspace_dir)
        if not moved:
            self._flush_save()
        try:
            state_file = settle_state_file(
                plc_name, workspace_dir, app_data_root=self._app_data_root
            )
        except OSError as exc:
            self._message(f"Could not move simulator settings: {exc}", "error")
            state_file = settle_state_file(plc_name, None, app_data_root=self._app_data_root)
        if state_file.path == self._state_path:
            return
        first_load = self._state_path is None
        previous = self._settings_workspace()
        self._state_path = state_file.path
        between_workspaces = previous is not None and self._settings_workspace() is not None
        # Without a load, the next change would write the settings in memory over the ones here.
        if first_load or (not moved and (state_file.held_settings or between_workspaces)):
            try:
                loaded = load_state(state_file.path)
            except (OSError, ValueError) as exc:
                self._message(
                    f"Could not read the simulator settings: {exc}. ClickNick starts without "
                    "them and replaces the file at the next change.",
                    "error",
                )
                loaded = SimulatorState()
            for key in loaded.unread_forces:
                self._message(
                    f"Could not restore the force on {key}: it is not a CLICK address. ClickNick "
                    "removed it from the simulator settings.",
                    "error",
                )
            for key, reason in loaded.unread_links:
                self._message(
                    f"Could not restore the bench link on {key}: {reason}. ClickNick removed it "
                    "from the simulator settings.",
                    "error",
                )
            loaded = replace(loaded, unread_links=(), unread_forces=())
            self._state = loaded
            if not first_load:
                self._plc_data_path = self._plc_data_mtime = None
                self._plc_data_missing = self._plc_data_warning = None
                self._notice, self._notices = None, self._notices + 1
            self._unsaved = False
            self._saved_settings = _file_bytes(state_file.path)
            self._restore_plc_data(loaded)
            self._restore_pending = True
            self._restored_forces = len(loaded.forces)
            self._restored_links = len(loaded.links)
            self._restore_when_known()
            self._emit("desired")
        else:
            if moved and workspace_dir is not None and self._state.plc_data is not None:
                self._plc_data_path = plc_data_path(self._state.plc_data, workspace_dir)
            if self._unsaved:
                self._schedule_save()
        self._remember_plc_data()
        if state_file.notice:
            self._set_notice(state_file.notice)

    @property
    def state_path(self) -> Path | None:
        return self._state_path

    @property
    def workspace_dir(self) -> Path | None:
        """The durable workspace of the connected project, or None for a temporary one."""
        return self._get_workspace_dir()

    @property
    def plc_name(self) -> str | None:
        """The PLC name in the project's Project.ini, or None if it names none."""
        return self._get_plc_name()
