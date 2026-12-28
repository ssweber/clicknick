"""Record the Simulator walkthrough for docs/tour/simulator.md.

Needs no CLICK install. The only mock is the connection to CLICK: this script
exports a conveyor program to CLICK ladder CSVs and nicknames, generates the
pyrung workspace from them the way a build does, and writes a Project.ini for
the hardware. mock_project.py does that part. Everything after that is real:
SimulatorWindow, its ConsolePanel, SimulationSession, the pyrung DAP subprocess
and its Modbus server.

    uv run --with pillow python devtools/record_simulator_gif.py

While pyrung's release is pending, set UV_NO_SYNC=1 so `uv run` keeps the editable
sibling checkouts from `make install-dev`.

Input is synthetic Tk events, so your own mouse is left alone, but the window
takes keyboard focus and stays on top while recording. The screen is captured,
because the Why popup is its own window. The pointer is drawn on
afterwards. The right-click menu's popup is a lookalike, but its labels and the
command it runs come from the app's real menu. The simulator listens on Modbus
port 502, so close any running simulation first.

To try encoding settings without recording again, add `--capture PATH` once, then
use `--from-capture PATH` with `--speed`, `--fps`, `--ticker-fps` or `--colors`.
"""

from __future__ import annotations

import argparse
import ctypes
import pickle
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
import zlib
from collections.abc import Callable, Iterator
from ctypes import wintypes
from dataclasses import astuple, dataclass
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

from mock_project import PROJECT_FILE, MockProject
from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageGrab
from sim_driver import Driver, Scene

from clicknick.app import ICON_PNG_BASE64  # Also makes the process DPI-aware, as the app is.
from clicknick.simulation_session import SimStatus, SimulationSession
from clicknick.views import sim_palette
from clicknick.views.simulator_window import SimulatorWindow
from clicknick.widgets.rung_canvas import COLORS

#: Draw the UI as a 125% display does. Fonts get real extra pixels, so text stays sharp.
#: Resizing a capture would only blur it.
UI_SCALE = 1.25
WINDOW_SIZE = (1125, 850)
CONSOLE_HEIGHT = 350
#: Where the Why popup opens, in the recorded area: right of the inputs that the scene turns on.
WHY_PLACE = (335, 85)
CAPTURE_FPS = 15
#: The highlight on the pointer, a big translucent dot so it reads at any gif scale.
DOT_RADIUS = 30
DOT_COLOR = (255, 214, 0)
DOT_ALPHA = 0.5
#: A click turns the dot orange and swells it for this long after the press.
CLICK_SECONDS = 0.45
CLICK_COLOR = (255, 90, 0)
CLICK_ALPHA = 0.65

# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------


def window_bounds(hwnd: int) -> tuple[int, int, int, int]:
    """Return the window's visible rectangle, without the invisible resize borders."""
    rect = wintypes.RECT()
    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    ctypes.windll.dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    return rect.left, rect.top, rect.right, rect.bottom


Box = tuple[int, int, int, int]


@dataclass
class Frame:
    start: float
    pixels: bytes
    pointer: tuple[int, int]
    #: How far the click highlight has played (0 to 1), or None with no click showing.
    click: float | None


class Recorder:
    """Grabs the window from a thread. Identical frames collapse into one."""

    def _run(self) -> None:
        period = 1 / CAPTURE_FPS
        last_pixels = b""
        last_pointer: tuple[int, int] | None = None
        last_click: float | None = None
        while not self._stop.is_set():
            started = time.monotonic()
            pixels = ImageGrab.grab(bbox=self.bounds, all_screens=True).convert("RGB").tobytes()
            pointer = self.pointer
            left = self.click_until - started
            click = round(1 - left / self.click_seconds, 2) if left > 0 else None
            if pixels != last_pixels or pointer != last_pointer or click != last_click:
                self.frames.append(Frame(started, zlib.compress(pixels, 1), pointer, click))
                last_pixels, last_pointer, last_click = pixels, pointer, click
            self._stop.wait(max(0.0, period - (time.monotonic() - started)))
        self.finished_at = time.monotonic()

    def __init__(self, bounds: tuple[int, int, int, int], ticker: Box) -> None:
        self.bounds = bounds
        self.ticker = ticker
        self.size = (bounds[2] - bounds[0], bounds[3] - bounds[1])
        self.pointer = (self.size[0] // 2, self.size[1] // 2)
        self.click_until = 0.0
        self.click_seconds = CLICK_SECONDS
        self.frames: list[Frame] = []
        self.finished_at = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="gif-capture")

    def start(self) -> None:
        self._thread.start()

    def show_click(self, seconds: float = CLICK_SECONDS) -> None:
        self.click_seconds = seconds
        self.click_until = time.monotonic() + seconds

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()


#: The Windows arrow's outline in pixels, tip at (0, 0).
_ARROW = [
    (0, 0),
    (0, 21.5),
    (5, 16.8),
    (8.4, 24.6),
    (11.8, 23.2),
    (8.4, 15.6),
    (15.2, 15.6),
]


@lru_cache
def _pointer_sprite() -> tuple[Image.Image, tuple[int, int]]:
    """Return a smooth white arrow with a dark edge and a soft shadow, and its tip position."""
    scale = 8
    margin = 6
    side = 44 * scale
    tip = margin * scale
    points = [(tip + ax * UI_SCALE * scale, tip + ay * UI_SCALE * scale) for ax, ay in _ARROW]

    arrow = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    draw = ImageDraw.Draw(arrow)
    draw.polygon(points, fill=(255, 255, 255, 255))
    draw.line([*points, points[0], points[1]], fill=(20, 20, 20, 255), width=scale, joint="curve")

    shadow = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    silhouette = arrow.getchannel("A").point(lambda alpha: alpha * 0.45)
    shadow.paste((0, 0, 0, 255), (scale, 2 * scale), silhouette)
    shadow = shadow.filter(ImageFilter.GaussianBlur(1.5 * scale))
    sprite = Image.alpha_composite(shadow, arrow)
    return sprite.resize((side // scale, side // scale), Image.Resampling.LANCZOS), (margin, margin)


@lru_cache
def _dot_mask(radius: int, alpha: float) -> Image.Image:
    """Return a smooth-edged circle, drawn large and scaled down since Pillow does not antialias."""
    scale = 4
    side = radius * 2 * scale
    mask = Image.new("L", (side, side), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, side - 1, side - 1), fill=round(255 * alpha))
    return mask.resize((radius * 2, radius * 2), Image.Resampling.LANCZOS)


def _stamp_dot(
    image: Image.Image,
    center: tuple[int, int],
    radius: int,
    color: tuple[int, int, int],
    alpha: float,
) -> None:
    box = (center[0] - radius, center[1] - radius)
    image.paste(color, box, _dot_mask(radius, round(alpha, 2)))


def _draw_pointer(image: Image.Image, pointer: tuple[int, int], click: float | None) -> None:
    if click is None:
        _stamp_dot(image, pointer, DOT_RADIUS, DOT_COLOR, DOT_ALPHA)
    else:
        radius = round(DOT_RADIUS * (1 + 0.3 * click))
        _stamp_dot(image, pointer, radius, CLICK_COLOR, CLICK_ALPHA - 0.25 * click)
    sprite, tip = _pointer_sprite()
    image.paste(sprite, (pointer[0] - tip[0], pointer[1] - tip[1]), sprite)


def _palette_sheet(samples: list[Image.Image]) -> Image.Image:
    """Return the samples plus dotted copies, so the palette has the blended colors too."""
    width, height = samples[0].size
    dotted: list[Image.Image] = []
    for sample, color, alpha in (
        (samples[-1], DOT_COLOR, DOT_ALPHA),
        (samples[len(samples) // 2], DOT_COLOR, DOT_ALPHA),
        (samples[-1], CLICK_COLOR, CLICK_ALPHA - 0.1),
    ):
        copy_ = sample.copy()
        for cy in range(DOT_RADIUS, height, DOT_RADIUS * 3):
            for cx in range(DOT_RADIUS, width, DOT_RADIUS * 3):
                _stamp_dot(copy_, (cx, cy), DOT_RADIUS, color, alpha)
        dotted.append(copy_)
    rows = [*samples, *dotted]
    sheet = Image.new("RGB", (width, height * len(rows)))
    for row, image in enumerate(rows):
        sheet.paste(image, (0, height * row))
    return sheet


def _exact_palette(sheet: Image.Image, colors: int) -> Image.Image:
    """Build a palette from the colors of the Simulator and its rungs, then add the most used.

    Flat UI colors stay exact this way. The padlock and LEDs cover few pixels, so choosing by use
    alone could lose them.
    """
    named = [*vars(sim_palette).values(), *COLORS.values()]
    chosen = {
        ImageColor.getrgb(value): None
        for value in named
        if isinstance(value, str) and value.startswith("#")
    }
    used = sheet.getcolors(maxcolors=sheet.width * sheet.height) or []
    for _count, color in sorted(used, key=lambda entry: entry[0], reverse=True):
        if len(chosen) >= colors:
            break
        chosen[color] = None
    palette = Image.new("P", (1, 1))
    palette.putpalette([channel for color in chosen for channel in color[:3]])
    return palette


@dataclass(frozen=True)
class Capture:
    """A recording before encoding, so you can encode again without recording again."""

    size: tuple[int, int]
    ticker: Box
    frames: list[Frame]

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = [astuple(frame) for frame in self.frames]
        path.write_bytes(pickle.dumps((self.size, self.ticker, rows)))

    @classmethod
    def load(cls, path: Path) -> Capture:
        size, ticker, rows = pickle.loads(path.read_bytes())  # noqa: S301 - written by this script
        return cls(size, ticker, [Frame(*row) for row in rows])


@dataclass(frozen=True)
class Encoding:
    #: Playback speed, as a multiple of the recording.
    speed: float = 1.2
    #: The most frames per second a moving pointer or typing gets.
    fps: float = 12.0
    #: The scan counter changes every frame. Showing it this often is enough to look alive.
    ticker_fps: float = 4.0
    #: The palette size. A smaller palette roughens antialiased text edges.
    colors: int = 256
    #: Final frame hold, in seconds of the finished gif.
    end_hold: float = 3.0


def _inside(inner: Box, outer: Box) -> bool:
    return (
        inner[0] >= outer[0]
        and inner[1] >= outer[1]
        and inner[2] <= outer[2]
        and inner[3] <= outer[3]
    )


def _keep_frames(capture: Capture, encoding: Encoding) -> list[Frame]:
    """Drop frames that are too close together and most scan-counter ticks."""
    size = capture.size
    frames = capture.frames
    kept = [frames[0]]
    shown = Image.frombytes("RGB", size, zlib.decompress(frames[0].pixels))
    for frame in frames[1:-1]:
        gap = frame.start - kept[-1].start
        if gap < 1 / encoding.fps:
            continue
        image = Image.frombytes("RGB", size, zlib.decompress(frame.pixels))
        same_pointer = frame.pointer == kept[-1].pointer and frame.click == kept[-1].click
        if same_pointer and gap < 1 / encoding.ticker_fps:
            changed = ImageChops.difference(shown, image).getbbox()
            if changed is None or _inside(changed, capture.ticker):
                continue
        kept.append(frame)
        shown = image
    kept.append(frames[-1])
    return kept


def write_gif(capture: Capture, path: Path, encoding: Encoding) -> None:
    """Encode the gif with one shared palette, so unchanged pixels stay the same between frames.

    `optimize` can then store those pixels as transparent. That is most of the size saving.
    """
    size = capture.size
    frames = _keep_frames(capture, encoding)
    # The window's 1 px border is translucent, so it shows the desktop behind it.
    inside = (1, 1, size[0] - 1, size[1] - 1)

    def picture(frame: Frame) -> Image.Image:
        image = Image.frombytes("RGB", size, zlib.decompress(frame.pixels))
        _draw_pointer(image, frame.pointer, frame.click)
        return image.crop(inside)

    # Sample across the recording so every LED and text color gets a palette entry.
    samples = [picture(frames[i]) for i in range(0, len(frames), max(1, len(frames) // 12))]
    samples.append(picture(frames[-1]))
    palette = _exact_palette(_palette_sheet(samples), encoding.colors)
    images: Iterator[Image.Image] = (
        picture(frame).quantize(palette=palette, dither=Image.Dither.NONE) for frame in frames
    )

    # GIF delays are in 10 ms steps. Round the running time, not each delay, so errors don't add up.
    stamps = [
        round((frame.start - frames[0].start) / encoding.speed * 100) * 10 for frame in frames
    ]
    durations = [max(20, after - stamp) for stamp, after in zip(stamps, stamps[1:], strict=False)]
    durations.append(round(encoding.end_hold * 1000))

    first = next(images)
    path.parent.mkdir(parents=True, exist_ok=True)
    first.save(
        path,
        save_all=True,
        append_images=images,
        duration=durations,
        loop=0,
        optimize=True,
        disposal=1,
    )
    print(
        f"{path}: {first.size[0]}x{first.size[1]}, {len(frames)} frames, "
        f"{sum(durations) / 1000:.1f}s, {path.stat().st_size / 1_000_000:.2f} MB"
    )


# ---------------------------------------------------------------------------
# Driving the window. A scene is a generator that yields seconds to wait. Driver is in
# sim_driver.py.
# ---------------------------------------------------------------------------


def walkthrough(driver: Driver) -> Scene:
    """Press Start and nothing happens. Ask why, and fix it on the panel."""
    sim = driver.sim
    yield from driver.wait_until(lambda: sim.status is SimStatus.READY, "the simulation", 60)
    yield from driver.wait_until(lambda: sim.modbus_available, "the Modbus server", 15)
    yield from driver.wait_until(lambda: "0 clients" in sim.modbus_text, "the Modbus client", 15)
    yield 0.3
    driver.recorder.start()
    yield 1.5

    # The machine is in STOP. Switch to RUN and press Start. Nothing happens.
    yield from driver.click(driver.mode_point("run"))
    driver.leave_canvas()
    yield from driver.wait_until(lambda: sim.switch_position == "run", "RUN")
    yield 0.9
    yield from driver.click(driver.switch_point("X001"), hold=1.2)
    yield 1.0

    # Ask why the motor is off, then why Running is off.
    yield from driver.ask_why(driver.output_point("Y001"), "Why is it OFF?", WHY_PLACE)
    yield 3.0
    yield from driver.trace_why("C1")
    yield 4.0

    # Turn on the inputs that hold Running off. Each switch writes its command to the Console.
    for address in ("X003", "X002", "X004"):
        yield from driver.click(driver.switch_point(address))
        yield 0.45
    yield from driver.click(driver.switch_point("X001"), hold=1.2)
    driver.leave_canvas()
    yield from driver.wait_until(lambda: driver.output("Y001") is True, "the motor output", 5)
    yield 1.0

    # Go back to the motor and ask again. Its rung is now green.
    popup = driver.win._why_popup
    yield from driver.click_button(popup._back_btn)
    yield 0.8
    yield from driver.click_button(popup._refresh_btn)
    yield from driver.wait_for_why()
    yield 3.0
    popup.close()
    yield 0.8

    # Force the motor off. The padlock shows, and the program can't change it.
    yield from driver.double_click(driver.output_point("Y001"))
    driver.leave_canvas()
    yield from driver.park()
    yield from driver.wait_until(lambda: driver.output("Y001") is False, "the forced output", 5)
    yield 2.0


def run_scene(root: tk.Misc, scene: Scene, on_done: Callable[[BaseException | None], None]) -> None:
    def step() -> None:
        try:
            delay = next(scene)
        except StopIteration:
            on_done(None)
            return
        except BaseException as exc:  # noqa: BLE001 - report it after cleaning up
            on_done(exc)
            return
        root.after(max(1, round(delay * 1000)), step)

    step()


def record(*, keep_workdir: bool) -> Capture:
    workdir = Path(tempfile.mkdtemp(prefix="clicknick_gif_"))
    print(f"Mock project: {workdir}")
    project = MockProject(workdir)
    # SimulatorWindow reads only these members of an AddressStore.
    store = SimpleNamespace(
        visible_state=project.rows(),
        add_observer=lambda _cb: None,
        remove_observer=lambda _cb: None,
    )

    root = tk.Tk()
    root.withdraw()
    root.tk.call("tk", "scaling", float(root.tk.call("tk", "scaling")) * UI_SCALE)
    root.iconphoto(True, tk.PhotoImage(data=ICON_PNG_BASE64))

    sim = SimulationSession(
        scheduler=root,
        get_analysis=lambda: project.analysis,
        get_project_ini=lambda: project.project_ini,
        session_name=f"clicknick-{PROJECT_FILE}-0",
        app_data_root=workdir / "appdata",
    )
    sim.set_state_location("ClickConveyor", None)
    # StartBtn is a pushbutton on this panel.
    sim.set_momentary("X001", True)

    win = SimulatorWindow(
        root,
        simulation=sim,
        get_store=lambda: store,
        get_analysis=lambda: project.analysis,
        open_dataview=lambda: None,
        title_suffix=PROJECT_FILE,
    )
    width, height = WINDOW_SIZE
    win.geometry(f"{width}x{height}+60+40")
    win.attributes("-topmost", True)
    win._console_h = CONSOLE_HEIGHT
    win.update()
    win._restore_console_height()
    win.update()
    win.focus_force()

    sim.turn_on()
    win.update()
    bounds = window_bounds(int(win.wm_frame(), 16))
    label = win._scan_label
    left, top = label.winfo_rootx() - bounds[0], label.winfo_rooty() - bounds[1]
    ticker = (left, top, left + label.winfo_width(), top + label.winfo_height())
    recorder = Recorder(bounds, ticker)
    failure: list[BaseException] = []

    def finished(error: BaseException | None) -> None:
        if error is not None:
            failure.append(error)
        root.quit()

    run_scene(root, walkthrough(Driver(win, sim, recorder)), finished)
    root.mainloop()
    recorder.stop()

    transcript = "".join(text for text, _tag in win._console_transcript)
    print("--- console transcript ---")
    print(transcript)
    print("--------------------------")

    win._on_close()
    sim.close()
    root.update()
    root.destroy()

    if failure:
        raise failure[0]
    if keep_workdir:
        print(f"Kept {workdir}")
    else:
        shutil.rmtree(workdir, ignore_errors=True)
    return Capture(recorder.size, recorder.ticker, recorder.frames)


def main() -> None:
    parser = argparse.ArgumentParser(description="Record the Simulator gif.")
    parser.add_argument("--output", type=Path, default=Path("dist/simulator-console.gif"))
    parser.add_argument("--keep-workdir", action="store_true", help="keep the mock project")
    parser.add_argument("--capture", type=Path, help="where to save the raw recording")
    parser.add_argument(
        "--from-capture", type=Path, help="encode this saved recording instead of recording"
    )
    defaults = Encoding()
    parser.add_argument(
        "--speed",
        type=float,
        default=defaults.speed,
        help="playback speed, as a multiple of the recording",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=defaults.fps,
        help="the most frames per second for a moving pointer or typing",
    )
    parser.add_argument(
        "--ticker-fps",
        type=float,
        default=defaults.ticker_fps,
        help="how many times a second the scan counter may change",
    )
    parser.add_argument(
        "--colors",
        type=int,
        default=defaults.colors,
        help="palette size. Fewer colors roughen text edges",
    )
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Windows only")
    if args.from_capture is not None:
        capture = Capture.load(args.from_capture)
    else:
        capture = record(keep_workdir=args.keep_workdir)
        if args.capture is not None:
            capture.save(args.capture)
    encoding = Encoding(
        speed=args.speed,
        fps=args.fps,
        ticker_fps=args.ticker_fps,
        colors=args.colors,
    )
    write_gif(capture, args.output, encoding)


if __name__ == "__main__":
    main()
