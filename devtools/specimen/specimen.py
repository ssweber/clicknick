"""Draw the specimen rungs as SVG, and write a page that compares them with a git commit.

    UV_NO_SYNC=1 uv run python devtools/specimen/specimen.py [draw] [--ref REF] [--out DIR]
    UV_NO_SYNC=1 uv run python devtools/specimen/specimen.py measure

``make specimen`` runs ``draw``, and ``make specimen-measure`` runs ``measure``.
devtools/specimen/README.md says what the pictures are for and when to measure.

``draw`` lays out each rung in ``rungs/`` with ``lay_out_rung``, the layout code that ships. It
measures text with the widths in ``metrics.json``, not with Tk, so every machine gets the same
layout. It writes each drawing to ``pictures/<name>.svg``. Then it compares each SVG with the one
in *REF* (HEAD by default) and writes ``compare.html`` into *DIR* (``dist/specimen`` by default).
The page shows only the pictures that changed, are new or are gone. Last, it writes ``all.html``
into *DIR*. That page shows every picture, with links to the files in ``pictures/``.

``measure`` measures each character in each font role with Tk and writes ``metrics.json``.
"""

from __future__ import annotations

import argparse
import difflib
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import laddercodec as lc

from clicknick.ladder.drawing import (
    FONTS,
    Arc,
    CellMarks,
    Line,
    Metrics,
    Oval,
    Poly,
    Rect,
    RungDrawing,
    Text,
    has_box,
    lay_out_rung,
    text_box,
)
from clicknick.widgets.rung_canvas import COLORS, FAMILY, FONT_SPECS

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RUNGS = HERE / "rungs"
PICTURES = HERE / "pictures"
MANIFEST = HERE / "specimen.toml"
METRICS = HERE / "metrics.json"

# The narrowest box limit that Review Changes uses (_BOX_LEAST in views/rung_panes.py)
BOX_LIMIT = 210
# The pixels of white around each drawing
PAD = 4
MARK_BACKGROUND = {"goes": "#ffeef0", "new": "#e6ffed"}
# The characters that measure always measures, besides those that the rungs use
ALWAYS_MEASURED = "".join(chr(c) for c in range(32, 127)) + "…"


@dataclass(frozen=True)
class Picture:
    """One picture to draw: a rung, its nicknames, its marks and its box limit."""

    name: str
    rung: lc.Rung
    nicknames: dict[str, str]
    marks: CellMarks | None = None
    box_max: float | None = None


def load_rungs() -> list[Picture]:
    """Return each rung in ``rungs/`` and each extra picture of the manifest, sorted by name.

    Raise SystemExit if the manifest names a rung or a nickname set that does not exist, or if
    a CSV does not hold exactly one rung.
    """
    manifest = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))
    sets: dict[str, dict[str, str]] = manifest["nicknames"]
    chosen: dict[str, str] = manifest.get("rungs", {})
    paths = {path.stem: path for path in sorted(RUNGS.glob("*.csv"))}
    problems = []

    def nicknames(owner: str, name: str) -> dict[str, str]:
        if name not in sets:
            problems.append(f"{owner} uses the nickname set {name!r}, which the manifest lacks.")
            return {}
        return sets[name]

    def read(owner: str, name: str) -> lc.Rung | None:
        if name not in paths:
            problems.append(f"{owner} names the rung {name!r}, and rungs/{name}.csv is missing.")
            return None
        rungs = lc.read_csv(paths[name])
        if len(rungs) != 1:
            problems.append(f"rungs/{name}.csv holds {len(rungs)} rungs. It must hold one.")
            return None
        return rungs[0]

    for name in chosen:
        if name not in paths:
            problems.append(f"[rungs] names {name!r}, and rungs/{name}.csv is missing.")
    found = []
    for name in paths:
        rung = read(f"rungs/{name}.csv", name)
        names = nicknames(f"rungs/{name}.csv", chosen.get(name, "plain"))
        if rung is not None:
            found.append(Picture(name, rung, names))
    for name, extra in manifest.get("extra", {}).items():
        owner = f"[extra.{name}]"
        if name in paths:
            problems.append(f"{owner} has the name of a rung in rungs/. Give it another name.")
        rung = read(owner, extra["rung"])
        names = nicknames(owner, extra.get("nicknames", chosen.get(extra["rung"], "plain")))
        marks = None
        if "marks" in extra:
            m = extra["marks"]
            cells = frozenset((row, col) for row, col in m.get("cells", []))
            values = frozenset((row, key) for row, key in m.get("values", []))
            marks = CellMarks(m["side"], cells, frozenset(m.get("rows", [])), values=values)
        if rung is not None:
            found.append(Picture(name, rung, names, marks))
    if problems:
        raise SystemExit("\n".join(problems))
    return sorted(found, key=lambda picture: picture.name)


def lay_out(picture: Picture, metrics: Metrics) -> RungDrawing:
    return lay_out_rung(
        picture.rung,
        metrics,
        nicknames=picture.nicknames,
        marks=picture.marks,
        box_max=picture.box_max,
    )


def every_picture(metrics: Metrics) -> list[tuple[Picture, RungDrawing]]:
    """Return each picture to draw with its layout.

    Each rung draws at full width. A rung whose output column holds a box also draws with the
    box limit of Review Changes, as ``<name>.box210``.
    """
    out = []
    for picture in load_rungs():
        drawing = lay_out(picture, metrics)
        out.append((picture, drawing))
        if has_box(picture.rung):
            narrow = Picture(
                f"{picture.name}.box{BOX_LIMIT}",
                picture.rung,
                picture.nicknames,
                picture.marks,
                BOX_LIMIT,
            )
            out.append((narrow, lay_out(narrow, metrics)))
    return out


# ---------------------------------------------------------------- the table of text widths


class MissingCharacter(Exception):
    """Raised when a text holds a character that metrics.json does not measure."""


def table_metrics(table: dict) -> Metrics:
    """Return the Metrics whose text widths are the sums of the widths in *table*."""
    widths = {role: table["roles"][role]["widths"] for role in FONTS}

    def measure(text: str, role: str) -> int:
        try:
            return sum(widths[role][c] for c in text)
        except KeyError as exc:
            raise MissingCharacter(f"{exc.args[0]!r} in role {role!r}") from None

    heights = {role: table["roles"][role]["height"] for role in FONTS}
    return Metrics.from_fonts(measure, heights)


def measure_table() -> int:
    """Measure each character in each font role with Tk, and write metrics.json.

    Print the largest difference between Tk's width of a text and the sum of its characters'
    widths, over every text that the specimen measures.
    """
    import tkinter as tk
    from tkinter import font as tkfont

    root = tk.Tk()
    root.withdraw()
    try:
        fonts = {}
        for role in FONTS:
            size, weight = FONT_SPECS[role]
            fonts[role] = tkfont.Font(root, family=FAMILY, size=size, weight=weight)
        texts: set[tuple[str, str]] = set()

        def tk_measure(text: str, role: str) -> int:
            texts.add((text, role))
            return fonts[role].measure(text)

        heights = {role: fonts[role].metrics("linespace") for role in FONTS}
        every_picture(Metrics.from_fonts(tk_measure, heights))
        used = {role: set(ALWAYS_MEASURED) for role in FONTS}
        for text, role in texts:
            used[role].update(text)
        table = {
            "family": FAMILY,
            "note": "Written by devtools/specimen/specimen.py measure. Widths and heights are in pixels.",
            "roles": {
                role: {
                    "size": FONT_SPECS[role][0],
                    "weight": FONT_SPECS[role][1],
                    "height": heights[role],
                    "ascent": fonts[role].metrics("ascent"),
                    "widths": {c: fonts[role].measure(c) for c in sorted(used[role])},
                }
                for role in FONTS
            },
        }
        worst = (0, "", "")
        for text, role in sorted(texts):
            summed = sum(table["roles"][role]["widths"][c] for c in text)
            gap = abs(fonts[role].measure(text) - summed)
            if gap > worst[0]:
                worst = (gap, text, role)
    finally:
        root.destroy()
    METRICS.write_text(
        json.dumps(table, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    print(
        f"Measured {sum(len(r['widths']) for r in table['roles'].values())} characters into {METRICS}."
    )
    where = f" ({worst[1]!r} in {worst[2]!r})" if worst[0] else ""
    print(
        f"Over {len(texts)} texts, the sum of the characters' widths differs from Tk's width "
        f"by at most {worst[0]} px{where}."
    )
    return 0


# ---------------------------------------------------------------- SVG


def num(value: float) -> str:
    """Return *value* rounded to 0.5, as SVG text with no trailing zeros."""
    halves = round(value * 2)
    if halves % 2 == 0:
        return str(halves // 2)
    return f"{halves // 2}.5" if halves > 0 else f"-{-halves // 2}.5"


def color(role: str) -> str:
    return COLORS.get(role, role)


def font_px(role: str) -> int:
    """Return the pixel size of a role's font at 100% scale (96 DPI), as Windows rounds it."""
    return round(FONT_SPECS[role][0] * 96 / 72)


def _arc_path(s: Arc) -> str:
    cx, cy = (s.x1 + s.x2) / 2 + PAD, (s.y1 + s.y2) / 2 + PAD
    rx, ry = (s.x2 - s.x1) / 2, (s.y2 - s.y1) / 2

    def point(degrees: float) -> str:
        angle = math.radians(degrees)
        return f"{num(cx + rx * math.cos(angle))} {num(cy - ry * math.sin(angle))}"

    # Tk measures angles counterclockwise on the screen. SVG's sweep flag 0 draws that way.
    large = 1 if abs(s.extent) > 180 else 0
    sweep = 0 if s.extent > 0 else 1
    return f"M{point(s.start)} A{num(rx)} {num(ry)} 0 {large} {sweep} {point(s.start + s.extent)}"


def svg_lines(shapes: Iterable, m: Metrics, ascents: dict[str, int]) -> list[str]:
    """Return one SVG element per shape, each on a line of its own."""
    out = []
    for s in shapes:
        if isinstance(s, Line):
            out.append(
                f'<line x1="{num(s.x1 + PAD)}" y1="{num(s.y1 + PAD)}" x2="{num(s.x2 + PAD)}" '
                f'y2="{num(s.y2 + PAD)}" stroke="{color(s.color)}" stroke-width="{num(s.width)}"/>'
            )
        elif isinstance(s, Rect):
            out.append(
                f'<rect x="{num(min(s.x1, s.x2) + PAD)}" y="{num(min(s.y1, s.y2) + PAD)}" '
                f'width="{num(abs(s.x2 - s.x1))}" height="{num(abs(s.y2 - s.y1))}" '
                f'fill="{color(s.fill) if s.fill else "none"}"'
                + (f' stroke="{color(s.outline)}"' if s.outline else "")
                + "/>"
            )
        elif isinstance(s, Oval):
            out.append(
                f'<ellipse cx="{num((s.x1 + s.x2) / 2 + PAD)}" cy="{num((s.y1 + s.y2) / 2 + PAD)}" '
                f'rx="{num(abs(s.x2 - s.x1) / 2)}" ry="{num(abs(s.y2 - s.y1) / 2)}" '
                f'fill="{color(s.fill) if s.fill else "none"}"'
                + (f' stroke="{color(s.outline)}"' if s.outline else "")
                + "/>"
            )
        elif isinstance(s, Arc):
            out.append(
                f'<path d="{_arc_path(s)}" fill="none" stroke="{color(s.color)}" '
                f'stroke-width="{num(s.width)}"/>'
            )
        elif isinstance(s, Poly):
            points = " ".join(num(p + PAD) for p in s.points)
            out.append(f'<polygon points="{points}" fill="{color(s.fill)}"/>')
        elif isinstance(s, Text):
            x1, y1, x2, _ = text_box(s, m)
            anchor = "" if s.anchor == "center" else s.anchor
            if "w" in anchor:
                x, align = x1, ""
            elif "e" in anchor:
                x, align = x2, ' text-anchor="end"'
            else:
                x, align = (x1 + x2) / 2, ' text-anchor="middle"'
            fill = color(s.color)
            out.append(
                f'<text x="{num(x + PAD)}" y="{num(y1 + ascents[s.font] + PAD)}" class="{s.font}"'
                + (f' fill="{fill}"' if fill != "#000000" else "")
                + align
                + f">{html.escape(s.text, quote=False)}</text>"
            )
        else:
            raise TypeError(f"no SVG form for {type(s).__name__}")
    return out


def svg(picture: Picture, drawing: RungDrawing, m: Metrics, ascents: dict[str, int]) -> str:
    """Return the SVG of *drawing*. The same drawing always gives the same text."""
    width = num(drawing.width + 2 * PAD)
    height = num(drawing.height + 2 * PAD)
    styles = ["line,rect{shape-rendering:crispEdges}"]
    for role in FONTS:
        weight = ";font-weight:bold" if FONT_SPECS[role][1] == "bold" else ""
        styles.append(f".{role}{{font-size:{font_px(role)}px{weight}}}")
    background = MARK_BACKGROUND[picture.marks.side] if picture.marks else "#ffffff"
    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="{FAMILY}, sans-serif" xml:space="preserve">',
        f"<style>{''.join(styles)}</style>",
        f'<rect class="bg" x="0" y="0" width="{width}" height="{height}" fill="{background}"/>',
        *svg_lines(drawing.shapes, m, ascents),
        "</svg>",
    ]
    return "\n".join(lines) + "\n"


def drawn() -> dict[str, str]:
    """Return the SVG text of every picture, by name. Nothing is written.

    A ``.box210`` picture that is the same as the rung's full-width picture is left out.
    """
    table = json.loads(METRICS.read_text(encoding="utf-8"))
    metrics = table_metrics(table)
    ascents = {role: table["roles"][role]["ascent"] for role in FONTS}
    texts: dict[str, str] = {}
    for picture, drawing in every_picture(metrics):
        text = svg(picture, drawing, metrics, ascents)
        if picture.box_max is not None:
            full_width = texts.get(picture.name.removesuffix(f".box{BOX_LIMIT}"))
            if text == full_width:
                continue
        texts[picture.name] = text
    return texts


def saved() -> dict[str, str]:
    """Return the SVG text of every picture in ``pictures/``, by name."""
    return {
        path.name.removesuffix(".svg"): path.read_text(encoding="utf-8")
        for path in PICTURES.glob("*.svg")
    }


def draw() -> list[str]:
    """Write every picture to ``pictures/`` and return their names.

    The script writes a file only when its text changed. It removes each SVG in ``pictures/``
    that no rung draws any more.
    """
    texts = drawn()
    PICTURES.mkdir(exist_ok=True)
    for name, text in texts.items():
        path = PICTURES / f"{name}.svg"
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8", newline="\n")
    for path in PICTURES.glob("*.svg"):
        if path.name.removesuffix(".svg") not in texts:
            path.unlink()
    return sorted(texts)


# ---------------------------------------------------------------- compare


def git_pictures(ref: str) -> dict[str, str]:
    """Return the text of each SVG in ``pictures/`` at the commit *ref*, by picture name."""
    folder = PICTURES.relative_to(ROOT).as_posix()
    listing = subprocess.run(
        ["git", "-C", str(ROOT), "ls-tree", "-r", ref, "--", folder],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    blobs = {}
    for line in listing.splitlines():
        meta, path = line.split("\t", 1)
        if path.endswith(".svg"):
            blobs[path.rsplit("/", 1)[-1].removesuffix(".svg")] = meta.split()[2]
    if not blobs:
        return {}
    out = subprocess.run(
        ["git", "-C", str(ROOT), "cat-file", "--batch"],
        check=True,
        capture_output=True,
        input="\n".join(blobs.values()).encode() + b"\n",
    ).stdout
    contents = {}
    pos = 0
    for name in blobs:
        end = out.index(b"\n", pos)
        size = int(out[pos:end].split()[2])
        contents[name] = out[end + 1 : end + 1 + size].decode("utf-8")
        pos = end + 1 + size + 1
    return contents


_COLOR = re.compile(r'(fill|stroke)="#[0-9a-fA-F]{6}"')


def tinted(text: str, tint: str) -> str:
    """Return the shapes of an SVG in one colour, with no background, for the overlay.

    Every shape and every text gets *tint*. A text with no fill is black, so it gets a fill
    too. A badge's letter is white, so that it shows on its square, which gets *tint*.
    """
    out = []
    for line in text.splitlines()[1:-1]:
        if 'class="bg"' in line or line.startswith("<style"):
            continue
        line = _COLOR.sub(lambda m: f'{m.group(1)}="{tint}"', line)
        if line.startswith("<text"):
            fill = "#ffffff" if 'class="badge"' in line else tint
            line = re.sub(r' fill="#[0-9a-fA-F]{6}"', "", line)
            line = line.replace("<text ", f'<text fill="{fill}" ', 1)
        out.append(line)
    return "\n".join(out)


def overlay(before: str, after: str) -> str:
    """Return an SVG with *before* in red and *after* in green on top, each at half opacity."""
    sizes = [re.search(r'width="([\d.]+)" height="([\d.]+)"', t) for t in (before, after)]
    width = max(float(s.group(1)) for s in sizes if s)
    height = max(float(s.group(2)) for s in sizes if s)
    style = re.search(r"<style>.*</style>", after)
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{num(width)}" height="{num(height)}" '
            f'viewBox="0 0 {num(width)} {num(height)}" font-family="{FAMILY}, sans-serif" '
            'xml:space="preserve">',
            style.group(0) if style else "",
            f'<rect x="0" y="0" width="{num(width)}" height="{num(height)}" fill="#ffffff"/>',
            '<g opacity="0.5">',
            tinted(before, "#e00000"),
            "</g>",
            '<g opacity="0.5">',
            tinted(after, "#00a000"),
            "</g>",
            "</svg>",
        ]
    )


PAGE_HEAD = """<!doctype html>
<html><head><meta charset="utf-8"><title>Rung pictures compared</title>
<style>
body { font-family: Segoe UI, sans-serif; margin: 16px; background: #f4f4f4; }
h1 { font-size: 18px; margin: 0 0 4px; }
h2 { font-size: 14px; margin: 0 0 4px; }
section { background: #fff; border: 1px solid #ccc; margin: 0 0 12px; padding: 8px; }
.note { color: #555; font-size: 12px; margin: 0 0 6px; }
.views { display: flex; gap: 16px; align-items: flex-start; flex-wrap: wrap; }
figure { margin: 0; }
figcaption { font-size: 11px; color: #666; margin-bottom: 2px; }
img { border: 1px solid #ddd; display: block; }
pre { font-size: 11px; background: #fafafa; border: 1px solid #eee; padding: 4px; overflow-x: auto; }
.del { color: #b00000; } .add { color: #007000; } .hunk { color: #666; }
</style></head><body>
"""


def text_diff(before: str, after: str, ref: str) -> str:
    """Return the HTML of the changed lines between two SVGs, as a unified diff."""
    lines = difflib.unified_diff(
        before.splitlines(), after.splitlines(), ref, "this drawing", lineterm="", n=1
    )
    out = []
    for line in lines:
        cls = {"-": "del", "+": "add", "@": "hunk"}.get(line[:1], "")
        text = html.escape(line)
        out.append(f'<span class="{cls}">{text}</span>' if cls else text)
    return "<pre>" + "\n".join(out) + "</pre>"


def write_page(names: list[str], ref: str, out: Path) -> tuple[int, int, int, int]:
    """Write ``compare.html`` and its pictures into *out*.

    Return the number of pictures that changed, are new, are the same, and are gone.
    """
    for folder in ("before", "after", "overlay"):
        shutil.rmtree(out / folder, ignore_errors=True)
        (out / folder).mkdir(parents=True)
    committed = git_pictures(ref)
    changed, new, same = [], [], []
    for name in names:
        current = (PICTURES / f"{name}.svg").read_text(encoding="utf-8")
        if name not in committed:
            new.append(name)
            (out / "after" / f"{name}.svg").write_text(current, encoding="utf-8")
        elif committed[name] == current:
            same.append(name)
        else:
            changed.append((name, committed[name], current))
            (out / "before" / f"{name}.svg").write_text(committed[name], encoding="utf-8")
            (out / "after" / f"{name}.svg").write_text(current, encoding="utf-8")
            (out / "overlay" / f"{name}.svg").write_text(
                overlay(committed[name], current), encoding="utf-8"
            )
    gone = sorted(set(committed) - set(names))
    for name in gone:
        (out / "before" / f"{name}.svg").write_text(committed[name], encoding="utf-8")

    r = html.escape(ref)
    parts = [
        PAGE_HEAD,
        f"<h1>Rung pictures: this drawing compared with {r}</h1>\n",
        f"<p>{len(changed)} changed, {len(new)} new, {len(same)} the same, {len(gone)} gone.</p>\n",
    ]
    for name, before, after in changed:
        label = html.escape(name)
        parts.append(
            f"<section><h2>{label}</h2>"
            '<div class="views">'
            f'<figure><figcaption>{r}</figcaption><img src="before/{label}.svg"></figure>'
            f'<figure><figcaption>This drawing</figcaption><img src="after/{label}.svg"></figure>'
            f"<figure><figcaption>Both: {r} in red, this drawing in green</figcaption>"
            f'<img src="overlay/{label}.svg"></figure>'
            f"</div>{text_diff(before, after, ref)}</section>\n"
        )
    for name in new:
        label = html.escape(name)
        parts.append(
            f'<section><h2>{label}</h2><p class="note">New. {r} has no such picture.</p>'
            f'<img src="after/{label}.svg"></section>\n'
        )
    for name in gone:
        label = html.escape(name)
        parts.append(
            f'<section><h2>{label}</h2><p class="note">Gone. No rung draws it any more.</p>'
            f'<img src="before/{label}.svg"></section>\n'
        )
    parts.append("</body></html>\n")
    (out / "compare.html").write_text("".join(parts), encoding="utf-8")
    return len(changed), len(new), len(same), len(gone)


ALL_HEAD = """<!doctype html>
<html><head><meta charset="utf-8"><title>All rung pictures</title>
<style>
body { font-family: Segoe UI, sans-serif; margin: 16px; background: #f4f4f4; }
h1 { font-size: 18px; margin: 0 0 8px; }
h2 { font-size: 13px; margin: 0 0 6px; }
section { background: #fff; border: 1px solid #ccc; margin: 0 0 10px; padding: 8px; }
img { display: block; margin: 0 0 6px; }
</style></head><body>
<h1>All rung pictures</h1>
"""


def write_all_page(names: list[str], out: Path) -> Path:
    """Write ``all.html`` into *out*: every picture, in name order, under its rung's name.

    A narrow copy sits right under its full-width picture. The page links to the files in
    ``pictures/``, so it holds no copies of them.
    """
    narrow = f".box{BOX_LIMIT}"
    try:
        link = Path(os.path.relpath(PICTURES, out)).as_posix()
    except ValueError:
        # A page on another drive has no relative path to the pictures.
        link = PICTURES.as_uri()
    parts = [ALL_HEAD]
    for name in names:
        if name.endswith(narrow):
            continue
        label = html.escape(name)
        parts.append(f"<section><h2>{label}</h2>")
        parts.append(f'<img src="{link}/{label}.svg" alt="{label}">')
        if name + narrow in names:
            parts.append(
                f'<img src="{link}/{label}{narrow}.svg" alt="{label}, box limit {BOX_LIMIT} px">'
            )
        parts.append("</section>\n")
    parts.append("</body></html>\n")
    out.mkdir(parents=True, exist_ok=True)
    page = out / "all.html"
    page.write_text("".join(parts), encoding="utf-8")
    return page


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", nargs="?", default="draw", choices=["draw", "measure"])
    parser.add_argument("--ref", default="HEAD", help="the commit to compare with (default HEAD)")
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / "specimen")
    args = parser.parse_args()
    if args.command == "measure":
        return measure_table()
    known = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--verify", "--quiet", f"{args.ref}^{{commit}}"],
        capture_output=True,
    )
    if known.returncode != 0:
        print(f"git does not know the commit {args.ref}.", file=sys.stderr)
        return 1
    try:
        names = draw()
    except MissingCharacter as exc:
        print(f"metrics.json does not measure {exc}. Run make specimen-measure.", file=sys.stderr)
        return 1
    changed, new, same, gone = write_page(names, args.ref, args.out)
    print(f"{len(names)} pictures: {changed} changed, {new} new, {same} the same, {gone} gone.")
    print(args.out / "compare.html")
    print(write_all_page(names, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
