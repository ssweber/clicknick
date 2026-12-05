"""The box table: what each laddercodec instruction shows when it draws as a box.

Every box has the same six parts, and one row of `BOXES` fills them for one laddercodec type:

- a title at the top left, in bold
- a corner text at the top right, such as the Timer's address or the Copy's kind
- lines of fields under the title
- the label of each input on the left edge
- the outputs on the right edge
- an icon beside the output, for the Out modes

`drawing.py` holds the one function that draws a box from a row. `box_spec()` returns a box with the
type's name and nothing else for a type that has no row, so every instruction draws. This module never
imports tkinter.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from laddercodec import (
    BlockCopy,
    Counter,
    Drum,
    Email,
    Fill,
    ForLoop,
    Home,
    Math,
    ModbusAddress,
    ModbusTcpTarget,
    OutVariant,
    Pack,
    PositionMove,
    RawInstruction,
    Receive,
    Search,
    Send,
    Shift,
    Timer,
    Undecoded,
    UnknownInstruction,
    Unpack,
    VelocityMove,
)
from laddercodec import Copy as CopyInstruction
from pyclickplc import BANKS, DataType
from pyclickplc.addresses import parse_address

# ---------------------------------------------------------------- the lines of a box


@dataclass(frozen=True)
class Field:
    """A bold name on the left and one or more values, each with its type badge and nickname.

    Two values show a range, such as ``DS30`` to ``DS33``. *partner* is the address that gives a constant
    value its badge, such as the destination of a Copy of ``1``. *keys* names the field of the
    instruction that each value shows, such as ``preset``. Review Changes marks a value by that name.
    """

    name: str
    values: tuple[str, ...]
    partner: str = ""
    keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class Info:
    """A bold name on the left and plain text on the right, one line tall.

    With *badge*, the text has its type badge before it, as a Send's Slave ID and Slave Addr have.
    *key* names the field of the instruction that the text shows, or is empty.
    """

    name: str
    text: str
    badge: bool = False
    key: str = ""


@dataclass(frozen=True)
class Plain:
    """One line of plain text, such as a Math formula."""

    text: str


@dataclass(frozen=True)
class Columns:
    """Headings over the value columns of the `Field` lines below, such as Setpoint and Current."""

    names: tuple[str, ...]


@dataclass(frozen=True)
class Pattern:
    """A Drum's steps: one line per step with its event or duration and a square per output."""

    heading: str
    steps: tuple[str, ...]
    rows: tuple[tuple[int, ...], ...]
    # Set when the box is too narrow for every output's square. Each row then ends in "…".
    cut: bool = False


@dataclass(frozen=True)
class Numbered:
    """A bold name, then numbered slots in columns of *per_column*, read down each column: ``1=C101``.

    An empty slot shows only its number, as ``5=``.
    """

    name: str
    items: tuple[str, ...]
    per_column: int = 4


Line = Field | Info | Plain | Columns | Pattern | Numbered

# ---------------------------------------------------------------- the outputs of a box


@dataclass(frozen=True)
class Bit:
    """A bit output: a wire, its label under the wire, and a circle with the address above it.

    *key* names the field of the instruction that holds the address.
    """

    label: str
    address: str
    key: str = ""


@dataclass(frozen=True)
class Word:
    """A word output: a wire, its label under the wire, and the address in square brackets.

    *key* names the field of the instruction that holds the address.
    """

    label: str
    address: str
    key: str = ""


Output = Bit | Word

# ---------------------------------------------------------------- one row of the table


def _nothing(_token: Any) -> tuple:
    return ()


def _blank(_token: Any) -> str:
    return ""


@dataclass(frozen=True)
class BoxSpec:
    """How to fill the six parts of a box from one laddercodec instruction.

    *inputs* returns the labels of the input slots down to the main input, top first, with None for a
    slot that has no label. The main input is the row that holds the instruction. Only a down counter
    has a slot above it. The labels of the slots below the main input come from `PIN_LABELS`, by the
    pin's name in laddercodec. The box's height in grid rows comes from `box_rows`. When
    *oneshot* is True and the instruction's ``oneshot`` is set, a small pulse follows the title.
    *min_lines* is the narrowest the box may be, counted in lines of address text, so it does not grow
    with the column width. *corner_key* names the field of the instruction that the corner text
    shows, or is empty.
    """

    title: Callable[[Any], str]
    corner: Callable[[Any], str] = _blank
    lines: Callable[[Any], Sequence[Line]] = _nothing
    inputs: Callable[[Any], Sequence[str | None]] = _nothing
    outputs: Callable[[Any], Sequence[Output]] = _nothing
    icon: Callable[[Any], str] = _blank
    oneshot: bool = False
    min_lines: float = 12
    corner_key: str = ""


# ---------------------------------------------------------------- names CLICK shows

TIME_UNITS = {"Tms": "ms", "Ts": "sec", "Tm": "min", "Th": "hour", "Td": "day"}
COMPARE_SIGNS = {"==": "=", "!=": "≠", ">": ">", "<": "<", ">=": "≥", "<=": "≤"}
PORT_NAMES = {
    "ethernet": "CPU Port:1",
    "wlan": "Wi-Fi",
    "cpu2": "CPU Port:2",
    "cpu3": "CPU Port:3",
    "slot0_1": "Slot0 Port:1",
    "slot0_2": "Slot0 Port:2",
    "slot1_1": "Slot1 Port:1",
    "slot1_2": "Slot1 Port:2",
}
# The word on a Copy's Option line, for each laddercodec convert. Every word here was seen in CLICK 4.00.
# A copy to text has its own words, which _copy_option picks.
COPY_CONVERT = {
    "to_value": "Character",
    "to_binary": "Binary",
    "to_ascii": "ASCII Code",
}


def _copy_option(token: Any) -> list[Line]:
    """Return the Option line of a Copy that converts its data, or no line."""
    convert = getattr(token, "convert", None)
    if not convert:
        return []
    if convert != "to_text":
        word = COPY_CONVERT.get(convert, convert)
    elif getattr(token, "exponential", False):
        word = "Exp."
    elif (
        _bank_type(getattr(token, "source", None) or getattr(token, "source_start", None))
        == DataType.FLOAT
    ):
        word = "Real"
    elif getattr(token, "suppress_zero", False):
        word = "Suppress"
    else:
        word = "Not Suppress"
    return [Info("Option", word)]


def _bank_type(address: object) -> DataType | None:
    """Return the data type of the bank of *address*, such as FLOAT for DF1, or None for anything else."""
    try:
        bank, _number = parse_address(str(address))
    except ValueError:
        return None
    return BANKS[bank].data_type


def _remote(token: Send | Receive) -> str:
    start = token.remote_start
    return start.address if isinstance(start, ModbusAddress) else str(start)


def _modbus_lines(token: Send | Receive) -> list[Line]:
    target = token.target
    lines: list[Line] = []
    if isinstance(target, ModbusTcpTarget):
        lines.append(Info("IPAddress", target.ip))
        lines.append(Info("ServerPortNo", str(target.port)))
    lines.append(Info("Slave ID", str(target.device_id), badge=True))
    # CLICK shows a code on a box that has none set, such as 16 on a Send of words.
    code = token.shown_function_code
    if code is not None:
        lines.append(Info("Modbus Function Code", f"{code:02}"))
    lines.append(Info("Slave Addr", _remote(token), badge=True, key="remote_start"))
    # CLICK names the count by what moves. Word Swap shows only for words, as ON or OFF.
    bits = _moves_bits(token)
    if token.quantity != 1:
        count = "NO. of Bits" if bits else "NO. of Master Addresses"
        lines.append(Info(count, str(token.quantity), key="quantity"))
    if not bits:
        lines.append(Info("Word Swap", "ON" if token.word_swap else "OFF", key="word_swap"))
    return lines


def _moves_bits(token: Send | Receive) -> bool:
    """Return True if the master addresses of *token* are bits, such as C180."""
    master = token.source if isinstance(token, Send) else token.dest
    return _bank_type(master) == DataType.BIT


def _modbus_title(name: str) -> Callable[[Any], str]:
    def title(token: Send | Receive) -> str:
        port = PORT_NAMES.get(token.target.com_port, token.target.com_port)
        return f"{name} ({port})"

    return title


def _drum_title(token: Drum) -> str:
    if token.kind == "event_drum":
        return "Drum (EventBase)"
    unit = TIME_UNITS.get(token.unit, token.unit)
    if token.kind == "time_event_drum":
        return f"Drum (Time&EventBase:{unit})"
    return f"Drum (TimeBase:{unit})"


def _drum_lines(token: Drum) -> list[Line]:
    if token.kind == "event_drum":
        heading, steps = "Event", token.events
    else:
        heading, steps = "Duration", token.presets
    lines: list[Line] = [Pattern(heading, tuple(steps), tuple(tuple(r) for r in token.pattern))]
    # CLICK shows all 16 output slots of a Drum, filled or not.
    outputs = tuple(o or "" for o in token.outputs)
    outputs += ("",) * max(0, 16 - len(outputs))
    lines.append(Numbered("Output", outputs))
    if token.jump_enabled:
        lines.append(Field("New Step", (token.jump_step,), keys=("jump_step",)))
    lines.append(Field("Current Step", (token.current_step,), keys=("current_step",)))
    if token.accumulator:
        lines.append(Field("Elapsed Time", (token.accumulator,), keys=("accumulator",)))
    return lines


def _out_mode_lines(token: OutVariant) -> list[Line]:
    lines: list[Line] = [
        Info("Unit", TIME_UNITS.get(token.unit, token.unit), key="unit"),
        Columns(("Setpoint", "Current")),
        Field("On Time", (token.on_preset, token.on_acc), keys=("on_preset", "on_acc")),
    ]
    if token.kind != "timed":
        lines.append(
            Field("Off Time", (token.off_preset, token.off_acc), keys=("off_preset", "off_acc"))
        )
    return lines


PIN_LABELS = {
    ".down": "Down",
    ".reset": "Reset",
    ".clock": "Clock",
    ".jump": "StepNo",
    ".jog": "Jog In",
}

OUT_MODE_ICONS = {"debounce": "wave", "flasher": "beacon", "timed": "clock", "toggle": "toggle"}

BOXES: dict[type, BoxSpec] = {
    Timer: BoxSpec(
        title=lambda t: "Timer(ON Delay)" if t.kind == "on_delay" else "Timer(OFF Delay)",
        corner=lambda t: t.done,
        corner_key="done",
        lines=lambda t: [
            Info("Current Value", "Retained" if t.retained else "Not Retained", key="retained"),
            Info("Unit", TIME_UNITS.get(t.unit, t.unit), key="unit"),
            Field("SetPoint", (t.preset,), partner=t.accumulator, keys=("preset",)),
            Field("Current", (t.accumulator,), keys=("accumulator",)),
        ],
        inputs=lambda t: ("Enable",),
        outputs=lambda t: (Bit("Output", t.done, "done"),),
    ),
    Counter: BoxSpec(
        title=lambda t: "Counter",
        corner=lambda t: t.done,
        corner_key="done",
        lines=lambda t: [
            Field("SetPoint", (t.preset,), partner=t.accumulator, keys=("preset",)),
            Field("Current", (t.accumulator,), keys=("accumulator",)),
        ],
        inputs=lambda t: (None, "Down") if t.kind == "count_down" else ("Up",),
        outputs=lambda t: (Bit("Complete", t.done, "done"),),
    ),
    CopyInstruction: BoxSpec(
        title=lambda t: "Copy",
        corner=lambda t: "Single",
        lines=lambda t: [
            *_copy_option(t),
            Field("Src", (t.source,), partner=t.dest, keys=("source",)),
            Field("Des", (t.dest,), keys=("dest",)),
        ],
        oneshot=True,
    ),
    BlockCopy: BoxSpec(
        title=lambda t: "Copy",
        corner=lambda t: "Block",
        lines=lambda t: [
            *_copy_option(t),
            Field("Src", (t.source_start, t.source_end), keys=("source_start", "source_end")),
            Field("Des", (t.dest_start, t.dest_end), keys=("dest_start", "dest_end")),
        ],
        oneshot=True,
    ),
    Fill: BoxSpec(
        title=lambda t: "Copy",
        corner=lambda t: "Fill",
        lines=lambda t: [
            Field("Src", (t.value,), partner=t.dest_start, keys=("value",)),
            Field("Des", (t.dest_start, t.dest_end), keys=("dest_start", "dest_end")),
        ],
        oneshot=True,
    ),
    Pack: BoxSpec(
        title=lambda t: "Copy",
        corner=lambda t: "Pack",
        lines=lambda t: [
            Field("Src", (t.source_start, t.source_end), keys=("source_start", "source_end")),
            Field("Des", (t.dest,), keys=("dest",)),
        ],
        oneshot=True,
    ),
    Unpack: BoxSpec(
        title=lambda t: "Copy",
        corner=lambda t: "Unpack",
        lines=lambda t: [
            Field("Src", (t.source,), keys=("source",)),
            Field("Des", (t.dest_start, t.dest_end), keys=("dest_start", "dest_end")),
        ],
        oneshot=True,
    ),
    Math: BoxSpec(
        title=lambda t: "Math" if t.mode == "decimal" else "Math (Hex)",
        lines=lambda t: [Plain(t.expression)],
        outputs=lambda t: (Word("Result", t.dest, "dest"),),
        oneshot=True,
        min_lines=15,
    ),
    Search: BoxSpec(
        title=lambda t: "Search",
        lines=lambda t: [
            Info("Continuous Search", "ON" if t.continuous else "OFF", key="continuous"),
            Field(
                f"Search  {COMPARE_SIGNS.get(t.op, t.op)}",
                (t.value,),
                partner=t.table_start,
                keys=("value",),
            ),
            Field("Range", (t.table_start, t.table_end), keys=("table_start", "table_end")),
        ],
        outputs=lambda t: (Word("Result", t.result, "result"), Bit("Found", t.found, "found")),
        oneshot=True,
    ),
    Shift: BoxSpec(
        title=lambda t: "Shift Register",
        lines=lambda t: [
            Field("Start", (t.start_bit,), keys=("start_bit",)),
            Field("End", (t.end_bit,), keys=("end_bit",)),
        ],
        inputs=lambda t: ("Data",),
    ),
    Drum: BoxSpec(
        title=_drum_title,
        lines=_drum_lines,
        inputs=lambda t: ("Enable",),
        outputs=lambda t: (Bit("Complete", t.completion_flag, "completion_flag"),),
        min_lines=18,
    ),
    Send: BoxSpec(
        title=_modbus_title("Send"),
        corner=lambda t: "MODBUS",
        lines=lambda t: [*_modbus_lines(t), Field("Master", (t.source,), keys=("source",))],
        outputs=lambda t: (
            Bit("Sending", t.sending, "sending"),
            Bit("Success", t.success, "success"),
            Bit("Error", t.error, "error"),
            *(
                (Word("ErrCode", t.exception_response, "exception_response"),)
                if t.exception_response
                else ()
            ),
        ),
        min_lines=15,
    ),
    Receive: BoxSpec(
        title=_modbus_title("Receive"),
        corner=lambda t: "MODBUS",
        lines=lambda t: [*_modbus_lines(t), Field("Master", (t.dest,), keys=("dest",))],
        outputs=lambda t: (
            Bit("Receiving", t.receiving, "receiving"),
            Bit("Success", t.success, "success"),
            Bit("Error", t.error, "error"),
            *(
                (Word("ErrCode", t.exception_response, "exception_response"),)
                if t.exception_response
                else ()
            ),
        ),
        min_lines=15,
    ),
    ForLoop: BoxSpec(
        title=lambda t: "For",
        lines=lambda t: [Field("", (t.count,), keys=("count",))],
        oneshot=True,
        min_lines=9,
    ),
    OutVariant: BoxSpec(
        title=lambda t: f"Out({t.kind.capitalize()})",
        lines=_out_mode_lines,
        inputs=lambda t: ("Enable",),
        outputs=lambda t: (Bit("Output", t.operand, "operand"),),
        icon=lambda t: OUT_MODE_ICONS.get(t.kind, ""),
        min_lines=15,
    ),
    Email: BoxSpec(title=lambda t: "Email"),
    Home: BoxSpec(title=lambda t: "Home Search"),
    VelocityMove: BoxSpec(title=lambda t: "Velocity Move"),
    PositionMove: BoxSpec(title=lambda t: "Position Move"),
    RawInstruction: BoxSpec(title=lambda t: t.class_name or "Instruction"),
    UnknownInstruction: BoxSpec(title=lambda t: "Unknown instruction"),
    Undecoded: BoxSpec(title=lambda t: "Not decoded"),
}


def box_spec(token: object) -> BoxSpec:
    """Return the table row for *token*, or a box with the type's name for a type that has no row."""
    for cls in type(token).__mro__:
        spec = BOXES.get(cls)
        if spec is not None:
            return spec
    name = type(token).__name__
    return BoxSpec(title=lambda _t: name)


def shown_keys(token: object) -> frozenset[str]:
    """Return the names of the fields of *token* that its box shows, each as one value.

    These are the fields that Review Changes can mark one by one. A field that the box shows
    in its title, in a formula or in a Drum's table is not one of them.
    """
    spec = box_spec(token)
    keys = {spec.corner_key} if spec.corner_key else set()
    for line in spec.lines(token):
        if isinstance(line, Field):
            keys.update(line.keys)
        elif isinstance(line, Info) and line.key:
            keys.add(line.key)
    keys.update(output.key for output in spec.outputs(token) if output.key)
    return frozenset(keys)


def box_rows(token: object) -> int:
    """Return the number of grid rows that laddercodec gives the box of *token*."""
    params = getattr(token, "cell_params", None)
    return int(params().get("visual_rows", 1)) if params else 1
