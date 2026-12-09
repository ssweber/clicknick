"""Checks of the helpers in drive.py."""

from __future__ import annotations

import time
import tkinter as tk

import pytest

from .drive import wait_until


def test_wait_until_raises_what_its_condition_raises_and_does_not_hang() -> None:
    """wait_until stops within its timeout when its condition raises."""
    root = tk.Tk()
    root.withdraw()
    try:

        def boom() -> bool:
            raise ValueError("the condition failed")

        start = time.monotonic()
        with pytest.raises(ValueError, match="the condition failed"):
            wait_until(root, boom, "nothing", timeout=1)
        assert time.monotonic() - start < 3
    finally:
        root.destroy()
