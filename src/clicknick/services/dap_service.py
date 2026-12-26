"""DAP subprocess service for pyrung simulation.

Manages a pyrung DAP adapter subprocess, handles the DAP wire protocol
(Content-Length framing over stdin/stdout), correlates requests to responses,
and dispatches events (pyrungScanFrame, stopped, etc.) via callbacks.

Every change to the simulation's state goes to pyrung as a console line, in a DAP
``evaluate`` request with the context ``"repl"`` (:meth:`DapService.console`). pyrung records
such a line in a recording as the user could type it. Requests that only read stay
structured requests.
"""

from __future__ import annotations

import enum
import json
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pyclickplc.addresses import normalize_address

from .project_workspace import NO_WINDOW, headless_python, project_environment


class DapRequestError(RuntimeError):
    """Raised when the adapter refuses a request or never answers it.

    *code* is pyrung's refusal code, such as ``unreached`` or ``read only``, and *targets*
    names the targets that the refusal is about. Both are empty when pyrung gives none.
    """

    def __init__(self, message: str, *, code: str = "", targets: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.targets = targets


class DapUnavailableError(DapRequestError):
    """Raised when the adapter is not running, has died or did not reply in time."""


class SimState(enum.Enum):
    IDLE = "idle"
    LAUNCHING = "launching"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"
    ERROR = "error"


PlcValue = bool | int | float | str

TagValues = dict[str, Any]
TagChange = dict[str, str]


def _coerce_string(value: str, tag_type: str) -> PlcValue:
    """Convert a DAP string value to its native Python type.

    *tag_type* is a pyrung ``TagType`` value: ``bool``, ``int``, ``dint``,
    ``real``, ``word`` or ``char``.
    """
    if tag_type == "bool":
        return value.lower() in ("true", "1")
    if tag_type in ("int", "dint", "word"):
        try:
            return int(value)
        except ValueError:
            return value
    if tag_type == "real":
        try:
            return float(value)
        except ValueError:
            return value
    return value


def _waiting_forces(entries: object) -> dict[str, PlcValue]:
    """Return pyrung's waiting forces (``[{address, tag, value}]``) keyed by address.

    A force whose tag has no address is keyed by its tag name. An entry with neither is
    skipped.
    """
    found: dict[str, PlcValue] = {}
    if not isinstance(entries, list):
        return found
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        key = entry.get("address") or entry.get("tag")
        if key:
            found[str(key)] = entry.get("value")
    return found


@dataclass(frozen=True)
class WaitingLink:
    """A bench link or cut that pyrung keeps until a rung uses its ends.

    *feedback* is the tag name that pyrung gives the feedback, or its CLICK address when the
    program has no tag there. *address* is the feedback's CLICK address, or None for a tag
    with no address. *end* says which end no rung uses: ``feedback``, ``enable`` or ``both``.
    """

    feedback: str
    address: str | None
    end: str


def _waiting_links(entries: object) -> dict[str, WaitingLink]:
    """Return pyrung's waiting links (``[{feedback, address, end}]``) keyed by address.

    A link whose feedback has no address is keyed by its feedback. An entry with neither is
    skipped. Rows of pyrung's link listing are read too. Only the rows marked ``waiting``
    count.
    """
    found: dict[str, WaitingLink] = {}
    if not isinstance(entries, list):
        return found
    for entry in entries:
        if not isinstance(entry, Mapping) or entry.get("waiting") is False:
            continue
        address = entry.get("address")
        feedback = entry.get("feedback") or address
        if not feedback:
            continue
        found[str(address or feedback)] = WaitingLink(
            str(feedback), None if address is None else str(address), str(entry.get("end") or "")
        )
    return found


def _console_words(arguments: dict[str, Any] | None) -> tuple[str, str]:
    """Return the verb and the first target of the console line in an ``evaluate`` request.

    The target loses the quotes that :func:`~clicknick.services.tag_names.name_word` put
    around it. Either part is ``""`` if the line has none.
    """
    line = str((arguments or {}).get("expression", "")).strip()
    verb, _, rest = line.partition(" ")
    rest = rest.lstrip()
    if rest[:1] in ("'", '"'):
        target = rest[1:].partition(rest[0])[0]
    else:
        target = rest.split(None, 1)[0] if rest else ""
    return verb, target


@dataclass(frozen=True)
class ForceListing:
    """pyrung's force listing: the forces that hold, by tag, and the ones that wait.

    *waiting* is keyed by CLICK address, or by tag name for a tag with no address.
    """

    forces: dict[str, PlcValue]
    waiting: dict[str, PlcValue]


#: The console verbs whose answers change the waiting forces or links, or the program's tags.
_WATCHED_VERBS = frozenset({"reload", "link", "unlink", "restore"})


class DapService:
    """Manages a pyrung DAP subprocess and provides a high-level API.

    All public methods are thread-safe.  Callbacks are invoked on the
    background reader thread. A callback must not call Tk, not even ``root.after``. That
    call waits for the Tk thread, and while it waits the reader reads nothing, so every
    request waits too. Post to a ``UiInbox`` instead (``clicknick.utils.scheduling``).
    """

    def __init__(
        self,
        *,
        on_state: Callable[[SimState, Exception | None], None] | None = None,
        on_tags: Callable[[TagValues], None] | None = None,
        on_changes: Callable[[list[TagChange]], None] | None = None,
        on_scan: Callable[[int | None], None] | None = None,
        on_frame: Callable[[], None] | None = None,
        on_output: Callable[[str], None] | None = None,
    ) -> None:
        self._on_state = on_state
        self._on_tags = on_tags
        self._on_changes = on_changes
        self._on_scan = on_scan
        self._on_frame = on_frame
        self._on_output = on_output

        self._proc: subprocess.Popen[bytes] | None = None
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._stderr_lines: list[str] = []
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._seq = 0
        self._pending: dict[int, threading.Event] = {}
        self._responses: dict[int, dict[str, Any]] = {}
        # The requests that run a ``reload``, ``link``, ``unlink`` or ``restore`` line, or ask
        # for the link listing, with their verb and target. The reader thread reads the
        # program's tags and the waiting links from the answers.
        self._watched: dict[int, tuple[str, str]] = {}
        # The process whose output the reader thread has read to the end, if any.
        self._ended: Any = None
        self._state = SimState.IDLE

        self._tag_types: dict[str, str] = {}
        self._program_tags: frozenset[str] | None = None
        self._tag_hints: dict[str, dict[str, Any]] = {}
        self._tag_groups: dict[str, list[str]] = {}
        self._tag_values: TagValues = {}
        self._scan_id: int | None = None
        self._runs = 0
        self._other_reloads = 0

        # The execution state that each pyrungScanFrame reports.
        self._mode: str = "stop"
        self._running = False
        self._speed: float | None = None
        self._actual_speed: float | None = None
        self._clock: datetime | None = None
        self._source: dict[str, str] = {}
        self._forces: dict[str, PlcValue] = {}
        self._waiting_forces: dict[str, PlcValue] = {}
        self._waiting_links: dict[str, WaitingLink] = {}
        self._pending_patches: dict[str, PlcValue] = {}
        self._links_revision = 0
        self._links_pending: dict[str, int] = {}

    @property
    def state(self) -> SimState:
        return self._state

    @property
    def scan_id(self) -> int | None:
        """Return the scan id from the latest scan frame or stopped event."""
        return self._scan_id

    @property
    def runs(self) -> int:
        """Return how many times the PLC went from STOP to RUN.

        pyrung then numbers the scans from 1 again, so a scan id means nothing in another run.
        The scan ids cannot show this. After a restart, the first frame that arrives can have a
        higher scan id than the last frame before it.
        """
        return self._runs

    @property
    def other_reloads(self) -> int:
        """Return how many times another client, such as ``pyrung live``, reloaded the program."""
        return self._other_reloads

    @property
    def tag_types(self) -> dict[str, str]:
        return dict(self._tag_types)

    @property
    def known_tags(self) -> frozenset[str]:
        """Return every pyrung tag name seen so far. The set is empty until the first scan."""
        return frozenset(self._tag_types.keys())

    @property
    def program_tags(self) -> frozenset[str] | None:
        """The tag names that a rung of the running program names, as the latest frame lists them.

        pyrung accepts a link only between these tags. The set is None until the first frame,
        and from a ``reload`` line that went through until the frame after it.
        """
        return self._program_tags

    @property
    def tag_hints(self) -> dict[str, dict[str, Any]]:
        return dict(self._tag_hints)

    @property
    def tag_groups(self) -> dict[str, list[str]]:
        return dict(self._tag_groups)

    @property
    def tag_values(self) -> TagValues:
        return dict(self._tag_values)

    @property
    def mode(self) -> str:
        """Return the PLC mode from the latest frame: ``"run"`` or ``"stop"``."""
        return self._mode

    @property
    def running(self) -> bool:
        """Return True while the executor is continuously scanning."""
        return self._running

    @property
    def speed(self) -> float | None:
        """Return the speed from the latest frame, as a multiple of wall time.

        0 means as fast as possible. The value is None until a frame reports a speed.
        """
        return self._speed

    @property
    def actual_speed(self) -> float | None:
        """Return how fast the simulation really ran, as a multiple of wall time."""
        return self._actual_speed

    @property
    def clock(self) -> datetime | None:
        """Return the PLC's date and time from the latest frame.

        The value is None until a frame reports the clock. pyrung 0.27.1 and older never do.
        """
        return self._clock

    @property
    def source(self) -> dict[str, str]:
        """Return what caused the latest frame: ``{"origin": "live"|"dap"|..., "command": ...}``."""
        return dict(self._source)

    @property
    def forces(self) -> dict[str, PlcValue]:
        """Return every active force from the latest frame, keyed as pyrung reports them."""
        return dict(self._forces)

    @property
    def waiting_forces(self) -> dict[str, PlcValue]:
        """Return every force that waits for a rung, from the latest frame.

        A force waits when no rung of the program uses its address. It holds nothing until a
        reload brings a rung that uses the address. Each force is keyed by its CLICK address,
        or by its tag name when the program gives the tag no address.
        """
        return dict(self._waiting_forces)

    @property
    def waiting_links(self) -> dict[str, WaitingLink]:
        """Return every bench link and cut that waits for a rung, as pyrung last listed them.

        A link waits when no rung of the program uses its feedback, its enable or both. It
        does nothing until a reload brings rungs that use both ends. A cut waits until a
        reload brings a program that links its feedback. Each link is keyed by its feedback's
        CLICK address, or by its feedback's tag name when the tag has no address.
        The frames, the link listing and the answers to ``link``, ``unlink``, ``restore`` and
        ``reload`` lines update it, in the order that pyrung sent them.
        """
        return dict(self._waiting_links)

    @property
    def pending_patches(self) -> dict[str, PlcValue]:
        """Return the writes that wait for the next scan, keyed as pyrung reports them."""
        return dict(self._pending_patches)

    @property
    def links_pending(self) -> dict[str, int]:
        """Return the simulated ms left on each delay that is running on a linked feedback.

        The keys are the feedback names that pyrung reports.
        """
        return dict(self._links_pending)

    @property
    def links_revision(self) -> int:
        """Return a value that changes when the feedback wiring changes (bench links, reloads)."""
        return self._links_revision

    @property
    def stderr_text(self) -> str:
        """Return everything the adapter has written to stderr so far."""
        with self._lock:
            return "\n".join(self._stderr_lines)

    # ------------------------------------------------------------------
    # DAP wire protocol
    # ------------------------------------------------------------------

    def _next_seq(self) -> int:
        with self._lock:
            self._seq += 1
            return self._seq

    def _write_message(self, message: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            return
        payload = json.dumps(message, separators=(",", ":")).encode("utf-8")
        header = f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii")
        # Several threads send requests, so a header and its payload must not interleave
        with self._write_lock:
            try:
                proc.stdin.write(header + payload)
                proc.stdin.flush()
            except OSError:
                pass

    def _read_message(self) -> dict[str, Any] | None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return None
        headers: dict[str, str] = {}
        while True:
            line = proc.stdout.readline()
            if line == b"":
                return None
            if line in (b"\r\n", b"\n"):
                break
            if b":" not in line:
                continue
            key, value = line.split(b":", 1)
            headers[key.decode("ascii").strip().lower()] = value.decode("ascii").strip()

        raw_length = headers.get("content-length")
        if raw_length is None:
            return None
        length = int(raw_length)
        payload = proc.stdout.read(length)
        if len(payload) != length:
            return None
        return json.loads(payload.decode("utf-8"))

    # ------------------------------------------------------------------
    # Request / response helpers
    # ------------------------------------------------------------------

    def _send_request(
        self, command: str, arguments: dict[str, Any] | None = None, *, wait: bool = True
    ) -> int:
        """Send a request and return its sequence number.

        With *wait*, the response is kept for :meth:`_wait_response`. Otherwise the reader
        thread drops it.
        """
        seq = self._next_seq()
        msg: dict[str, Any] = {
            "seq": seq,
            "type": "request",
            "command": command,
        }
        if arguments:
            msg["arguments"] = arguments
        with self._lock:
            if wait:
                event = self._pending[seq] = threading.Event()
                # _kill drops the process before it releases the waiting requests, so a
                # request that registers after that release sees no process here.
                if self._proc is None or self._ended is self._proc:
                    event.set()  # No answer can come.
            if command == "evaluate":
                words = _console_words(arguments)
                if words[0] in _WATCHED_VERBS:
                    self._watched[seq] = words
            elif command == "pyrungListLinks":
                self._watched[seq] = (command, "")
        self._write_message(msg)
        return seq

    def _wait_response(self, seq: int, timeout: float | None = 10.0) -> dict[str, Any] | None:
        event = self._pending.get(seq)
        if event is None:
            return None
        if not event.wait(timeout):
            with self._lock:
                self._pending.pop(seq, None)
            return None
        with self._lock:
            self._pending.pop(seq, None)
            return self._responses.pop(seq, None)

    def _send_and_wait(
        self, command: str, arguments: dict[str, Any] | None = None, timeout: float | None = 10.0
    ) -> dict[str, Any] | None:
        seq = self._send_request(command, arguments)
        return self._wait_response(seq, timeout)

    def _request(
        self, command: str, arguments: dict[str, Any] | None = None, timeout: float | None = 10.0
    ) -> dict[str, Any]:
        """Send a request and return its body, raising DapRequestError on failure.

        *timeout* is in seconds. None waits until pyrung answers or the process ends.
        """
        if self._proc is None:
            raise DapUnavailableError("the simulation is not running")
        resp = self._send_and_wait(command, arguments, timeout)
        if resp is None:
            raise DapUnavailableError("the simulation did not answer")
        if not resp.get("success"):
            body = resp.get("body")
            body = body if isinstance(body, Mapping) else {}
            targets = body.get("targets")
            raise DapRequestError(
                resp.get("message") or f"{command} failed",
                code=str(body.get("code") or ""),
                targets=tuple(str(t) for t in targets) if isinstance(targets, list) else (),
            )
        return resp.get("body") or {}

    def _handle_response(self, msg: dict[str, Any]) -> None:
        request_seq = msg.get("request_seq")
        if request_seq is not None:
            with self._lock:
                verb, target = self._watched.pop(request_seq, ("", ""))
                event = self._pending.get(request_seq)
                if event is not None:
                    self._responses[request_seq] = msg
            if verb == "reload" and msg.get("success"):
                # The new program may know other tags. pyrung lists them in the frame that it
                # sends after this response.
                self._program_tags = None
            if msg.get("success"):
                body = msg.get("body")
                if isinstance(body, Mapping):
                    self._cache_answer_waiting(body, verb == "reload")
                    self._cache_answer_links(body, verb, target)
            if event is not None:
                event.set()

    def _cache_answer_waiting(self, body: Mapping[str, Any], reload: bool) -> None:
        """Take the waiting forces from an answer that lists all of them.

        The answers to ``force``, ``unforce``, ``clear_forces`` and ``mode`` list every waiting
        force in ``waitingForces``. The answer to ``pyrungListForces`` lists them in
        ``waiting``. The answer to a reload has an entry in ``carried`` for each force that
        waits after it. The reader thread calls this, so answers and frames update the waiting
        forces in the order that pyrung sent them.
        """
        listed = body.get("waitingForces")
        if not isinstance(listed, list):
            listed = body.get("waiting")
        if isinstance(listed, list):
            self._waiting_forces = _waiting_forces(listed)
            return
        carried = body.get("carried")
        if reload and isinstance(carried, list):
            self._waiting_forces = _waiting_forces(
                [
                    {
                        "address": entry.get("new"),
                        "tag": entry.get("to"),
                        "value": entry.get("value"),
                    }
                    for entry in carried
                    if isinstance(entry, Mapping)
                    and entry.get("kind") == "force"
                    and entry.get("waiting")
                    and not entry.get("dropped")
                ]
            )

    def _cache_answer_links(self, body: Mapping[str, Any], verb: str, target: str) -> None:
        """Take the waiting links from the answer to the request with *verb* and *target*.

        The link listing and the answer to a reload list every link that waits. The answer
        to a ``link`` or ``unlink`` line says whether the link on *target* waits. A ``restore``
        line that went through leaves no link waiting on *target*.
        """
        if verb == "pyrungListLinks":
            self._waiting_links = _waiting_links(body.get("links"))
            return
        carried = body.get("carried")
        if verb == "reload" and isinstance(carried, list):
            self._waiting_links = _waiting_links(
                [
                    {
                        "feedback": entry.get("to"),
                        "address": entry.get("new"),
                        "end": entry.get("end"),
                    }
                    for entry in carried
                    if isinstance(entry, Mapping)
                    and entry.get("kind") in ("link", "cut")
                    and entry.get("waiting")
                    and not entry.get("dropped")
                ]
            )
            return
        if verb not in ("link", "unlink", "restore"):
            return
        named = {target, normalize_address(target)} - {None}
        found = {
            key: entry
            for key, entry in self._waiting_links.items()
            if named.isdisjoint((key, entry.feedback, entry.address))
        }
        if body.get("waiting") is True:
            address = body.get("address")
            address = None if address is None else str(address)
            found[address or target] = WaitingLink(target, address, str(body.get("end") or ""))
        self._waiting_links = found

    def _cache_tag_metadata(self, trace: dict[str, Any]) -> None:
        tag_types = trace.get("tagTypes")
        if isinstance(tag_types, Mapping):
            # An empty program lists no tags, and that is an answer too.
            names = frozenset(tag_types)
            if names != self._program_tags:
                self._program_tags = names
        if tag_types:
            self._tag_types = tag_types
        tag_hints = trace.get("tagHints")
        if tag_hints:
            self._tag_hints = tag_hints
        tag_groups = trace.get("tagGroups")
        if tag_groups:
            self._tag_groups = tag_groups

    def _coerce_tag_values(self, tag_values: Mapping[str, Any]) -> TagValues:
        """Coerce string values to native types using cached tagTypes."""
        coerced: TagValues = {}
        for tag, value in tag_values.items():
            tag_type = self._tag_types.get(tag, "")
            if isinstance(value, str):
                coerced[tag] = _coerce_string(value, tag_type)
            else:
                coerced[tag] = value
        return coerced

    def _cache_execution_state(self, body: dict[str, Any], trace: dict[str, Any]) -> None:
        mode = body.get("mode")
        if mode in ("run", "stop"):
            if mode == "run" and self._mode == "stop":
                self._runs += 1
            self._mode = mode
        running = body.get("running")
        if running is not None:
            self._running = bool(running)
        speed = body.get("speed")
        if isinstance(speed, int | float) and not isinstance(speed, bool):
            self._speed = float(speed)
        actual = body.get("actualSpeed")
        self._actual_speed = (
            float(actual)
            if isinstance(actual, int | float) and not isinstance(actual, bool)
            else None
        )
        clock = body.get("rtc")
        if isinstance(clock, str):
            try:
                self._clock = datetime.fromisoformat(clock)
            except ValueError:
                self._clock = None
        source = body.get("source")
        if isinstance(source, Mapping):
            self._source = {
                "origin": str(source.get("origin") or ""),
                "command": str(source.get("command") or ""),
            }
            if self._source["origin"] != "dap" and self._source["command"].split()[:1] == [
                "reload"
            ]:
                self._other_reloads += 1
        elif isinstance(source, str):
            self._source = {"origin": source, "command": ""}
        else:
            self._source = {}
        pending = body.get("pendingPatches")
        if isinstance(pending, Mapping):
            self._pending_patches = self._coerce_tag_values(pending)
        forces = trace.get("forces")
        if isinstance(forces, Mapping):
            self._forces = self._coerce_tag_values(forces)
        waiting = body.get("waiting")
        if isinstance(waiting, Mapping):
            self._waiting_forces = _waiting_forces(waiting.get("forces"))
            self._waiting_links = _waiting_links(waiting.get("links"))
        revision = body.get("linksRevision")
        if isinstance(revision, int) and not isinstance(revision, bool):
            self._links_revision = revision
        pending_links = body.get("linksPending")
        if isinstance(pending_links, Mapping):
            self._links_pending = {
                str(tag): int(ms)
                for tag, ms in pending_links.items()
                if isinstance(ms, int | float) and not isinstance(ms, bool)
            }

    def _handle_scan_frame(self, body: dict[str, Any]) -> None:
        trace = body.get("trace") or {}
        self._cache_tag_metadata(trace)
        # Cache the scan id before on_tags fires so a listener handling the
        # values can pair them with the correct scan.
        self._scan_id = body.get("scanId")
        self._cache_execution_state(body, trace)

        tag_values = trace.get("tagValues")
        if tag_values is not None:
            tag_values = self._coerce_tag_values(tag_values)
            self._tag_values = tag_values
            if self._on_tags:
                self._on_tags(dict(tag_values))

        if self._on_scan:
            self._on_scan(self._scan_id)

        changes = body.get("changes", [])
        if changes and self._on_changes:
            self._on_changes(changes)

        if self._on_frame:
            self._on_frame()

    def _extract_tag_data_from_trace(self, body: dict[str, Any]) -> None:
        trace = body.get("trace") or body
        self._cache_tag_metadata(trace)
        tag_values = trace.get("tagValues")
        if tag_values:
            tag_values = self._coerce_tag_values(tag_values)
            self._tag_values = tag_values
            if self._on_tags:
                self._on_tags(dict(tag_values))

    def _set_state(self, state: SimState, error: Exception | None = None) -> None:
        self._state = state
        if self._on_state:
            self._on_state(state, error)

    def _handle_event(self, msg: dict[str, Any]) -> None:
        event_name = msg.get("event", "")
        body = msg.get("body", {})

        if event_name == "stopped":
            reason = body.get("reason", "")
            if reason == "entry":
                self._set_state(SimState.STOPPED)
            elif reason == "pause":
                self._set_state(SimState.PAUSED)
            else:
                self._set_state(SimState.PAUSED)
            # A step or a pause reports the scan that it stopped on. Store that scan id before
            # the trace calls on_tags, so that listeners pair the values with this scan.
            scan_id = body.get("scanId")
            if scan_id is not None:
                self._scan_id = scan_id
            self._extract_tag_data_from_trace(body)
            if scan_id is not None and self._on_scan:
                self._on_scan(scan_id)

        elif event_name == "pyrungScanFrame":
            self._handle_scan_frame(body)

        elif event_name == "output":
            text = body.get("output")
            if text and self._on_output:
                self._on_output(str(text))

        elif event_name == "terminated":
            self._set_state(SimState.IDLE)

    # ------------------------------------------------------------------
    # Reader thread
    # ------------------------------------------------------------------

    def _reader_loop(self) -> None:
        proc = self._proc
        while True:
            msg = self._read_message()
            if msg is None:
                # No answer can come now. A request waits with no time limit while pyrung runs
                # scans, so release every waiting request, and each one sent from now on.
                with self._lock:
                    self._ended = proc
                    if proc is self._proc:
                        for event in self._pending.values():
                            event.set()
                self._set_state(SimState.ERROR, None)
                break
            msg_type = msg.get("type")
            if msg_type == "response":
                self._handle_response(msg)
            elif msg_type == "event":
                self._handle_event(msg)

    def _stderr_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for raw_line in proc.stderr:
            line = raw_line.decode("utf-8", errors="replace").rstrip()
            if line:
                with self._lock:
                    self._stderr_lines.append(line)

    def _drain_stderr(self) -> str:
        with self._lock:
            lines = self._stderr_lines.copy()
            self._stderr_lines.clear()
        return "\n".join(lines)

    def _kill(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=3)
            except Exception:
                pass
        with self._lock:
            for event in self._pending.values():
                event.set()
            self._pending.clear()
            self._responses.clear()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def launch(
        self,
        project_dir: Path,
        *,
        snapshot_path: Path | None = None,
        session_name: str = "clicknick",
        modbus: Mapping[str, Any] | None = None,
        speed: float | None = None,
        start_mode: str | None = None,
        keep_forces_on_run: bool | None = None,
    ) -> None:
        """Start the DAP subprocess and launch the pyrung project.

        *project_dir* must contain a ``run.py`` generated by
        ``ladder_to_pyrung_project()``. The other arguments are optional.

        - *modbus* (``{"host", "port"}``) starts a Modbus TCP server inside the session.
        - *speed* paces scanning against wall time (0 = unpaced).
        - *start_mode* is ``"stop"`` or ``"run"``.
        - *keep_forces_on_run* keeps forces through the STOP -> RUN transition instead of
          clearing them.

        Autoreload stays off. If a program file changes while the simulation runs, after a
        CLICK save or an edit, the simulation keeps the old program until you send a
        ``reload`` line with :meth:`console`.
        """
        if self._proc is not None:
            self.terminate()

        # pyrung resolves the path of run.py. It looks for the TagMap first among modules whose
        # file is under that resolved folder, and at a write it loads again only those modules.
        # The modules load from PYTHONPATH and the working folder. If those reached the folder
        # through a junction or a subst drive, no module's file would be under the resolved
        # folder.
        project_dir = project_dir.resolve()
        run_py = project_dir / "run.py"
        if not run_py.is_file():
            raise FileNotFoundError(f"No run.py found in {project_dir}")

        self._set_state(SimState.LAUNCHING)

        self._proc = subprocess.Popen(
            [headless_python(), "-m", "pyrung.dap"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(project_dir),
            env=project_environment(project_dir),
            creationflags=NO_WINDOW,
        )

        self._stderr_lines.clear()
        self._reader_thread = threading.Thread(
            target=self._reader_loop, daemon=True, name="dap-reader"
        )
        self._stderr_thread = threading.Thread(
            target=self._stderr_loop, daemon=True, name="dap-stderr"
        )
        self._reader_thread.start()
        self._stderr_thread.start()

        resp = self._send_and_wait("initialize")
        if resp is None or not resp.get("success"):
            stderr = self._drain_stderr()
            self._kill()
            failed = "the simulation process did not start"
            raise RuntimeError(f"{failed}\n{stderr}" if stderr else failed)

        launch_args: dict[str, object] = {
            "program": str(run_py),
            "session": session_name,
        }
        if snapshot_path is not None:
            launch_args["snapshotPath"] = str(snapshot_path)
        if modbus is not None:
            launch_args["modbus"] = dict(modbus)
        if speed is not None:
            launch_args["speed"] = float(speed)
        if start_mode is not None:
            launch_args["startMode"] = start_mode
        if keep_forces_on_run is not None:
            launch_args["keepForcesOnRun"] = keep_forces_on_run
        resp = self._send_and_wait("launch", launch_args, timeout=60.0)
        if resp is None or not resp.get("success"):
            error_msg = (resp or {}).get("message") or str(resp)
            stderr = self._drain_stderr()
            self._kill()
            detail = f"{error_msg}\n{stderr}" if stderr else error_msg
            raise RuntimeError(f"pyrung could not load the program: {detail}")

        # The adapter always answers configurationDone. If no answer comes, the adapter died
        # or hung after launch.
        resp = self._send_and_wait("configurationDone")
        if resp is None or not resp.get("success"):
            stderr = self._drain_stderr()
            self._kill()
            failed = "the simulation stopped answering after it loaded the program"
            raise RuntimeError(f"{failed}\n{stderr}" if stderr else failed)

    def terminate(self) -> None:
        """Shut down the DAP subprocess."""
        if self._proc is None:
            return
        try:
            self._send_request("disconnect", wait=False)
        except OSError:
            pass
        self._kill()
        self._set_state(SimState.IDLE)

    # ------------------------------------------------------------------
    # Console lines
    # ------------------------------------------------------------------

    def console(
        self, line: str, *, timeout: float | None = 10.0, wait: bool = True
    ) -> dict[str, Any]:
        """Run *line* as a console command in pyrung and return the answer's body.

        The line goes in an ``evaluate`` request with the context ``"repl"``, on the same
        connection as every other request, so pyrung runs the lines in the order sent. The
        body holds the console's text in ``result`` and the same fields as the answer to the
        matching structured request, such as ``carried`` for ``reload``.

        If pyrung refuses the line, nothing changes in pyrung, and this raises
        :class:`DapRequestError` with pyrung's text. *timeout* is in seconds. None waits
        until pyrung answers or the process ends. With *wait* False, this returns ``{}`` at
        once and never sees the answer, so a refusal goes unseen.

        pyrung sends no event when it starts to scan. So a ``continue`` line sets the state
        to RUNNING once it is sent.
        """
        if self._proc is None:
            raise DapUnavailableError("the simulation is not running")
        arguments = {"expression": line, "context": "repl"}
        if wait:
            body = self._request("evaluate", arguments, timeout)
        else:
            self._send_request("evaluate", arguments, wait=False)
            body = {}
        if _console_words(arguments)[0] == "continue":
            self._set_state(SimState.RUNNING)
        return body

    def modbus_info(self) -> dict[str, Any]:
        """Return the state of the session's Modbus server.

        The result is ``{running, host, port, clients, error}``.
        """
        return self._request("pyrungModbusInfo", timeout=3.0)

    def list_forces(self) -> ForceListing:
        """Return every force, held or waiting. Raise if the simulation does not answer."""
        body = self._request("pyrungListForces")
        return ForceListing(dict(body.get("forces") or {}), _waiting_forces(body.get("waiting")))

    def list_links(self) -> dict[str, Any]:
        """Return the program's links and the bench changes as ``{bench, revision, links}``."""
        return self._request("pyrungListLinks")

    # ------------------------------------------------------------------
    # Causal analysis
    # ------------------------------------------------------------------

    def cause(self, tag: str, *, scan: int | None = None, to: Any = None) -> dict[str, Any] | None:
        """Query a causal chain for *tag*.

        Returns the response body dict or None on failure.
        """
        query = f"cause:{tag}"
        if scan is not None:
            query = f"cause:{tag}@{scan}"
        elif to is not None:
            query = f"cause:{tag}:{to}"
        resp = self._send_and_wait("pyrungCausal", {"query": query})
        if resp and resp.get("success"):
            return resp.get("body")
        return None

    # ------------------------------------------------------------------
    # Tag queries via LiveServer console
    # ------------------------------------------------------------------

    def read_tags(self) -> TagValues:
        """Return the latest cached tag values."""
        return dict(self._tag_values)
