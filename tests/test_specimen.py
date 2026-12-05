"""Check that the rung specimen in devtools/specimen still draws the saved pictures."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "devtools" / "specimen"))

import specimen  # noqa: E402

HOW_TO_APPROVE = (
    "Run `make specimen UV_NO_SYNC=1` and look at dist/specimen/compare.html. "
    "If the new drawings are right, commit the pictures it changed."
)


def test_every_rung_draws_its_saved_picture():
    drawn = specimen.drawn()
    saved = specimen.saved()
    assert drawn, "devtools/specimen/rungs draws no picture"
    changed = sorted(name for name in drawn.keys() & saved.keys() if drawn[name] != saved[name])
    new = sorted(drawn.keys() - saved.keys())
    gone = sorted(saved.keys() - drawn.keys())
    problems = [
        f"{label}: {', '.join(names)}"
        for label, names in (("changed", changed), ("not saved", new), ("no rung", gone))
        if names
    ]
    assert not problems, "; ".join(problems) + ". " + HOW_TO_APPROVE
