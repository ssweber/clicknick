"""Read a file that ClickNick decides by, and tell "does not exist" apart from "cannot be read".

ClickNick offers to make a workspace only when no file records one for the PLC. A file that
exists but cannot be read now may still record one. Such a file is never taken as missing.
"""

from __future__ import annotations

from pathlib import Path


class UnreadableFileError(Exception):
    """Raised when a file may exist, but ClickNick cannot read what it holds.

    *damaged* is True when ClickNick read the file and could not make sense of it, such as
    an empty file or text that is not valid JSON. It is False when the file could not be
    opened or read, such as while another program holds it open.
    """

    def __init__(self, path: Path, reason: str, *, damaged: bool) -> None:
        super().__init__(f"Could not read {path}: {reason}")
        self.path = path
        self.reason = reason
        self.damaged = damaged


def read_text_if_present(path: Path) -> str | None:
    """Return the text of *path*, or None if the file does not exist.

    Only FileNotFoundError counts as "does not exist". Raise UnreadableFileError for every
    other failure, such as a file that another program holds open, a denied access or text
    that is not UTF-8.
    """
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        reason = exc.strerror or str(exc) or type(exc).__name__
        raise UnreadableFileError(path, reason.rstrip("."), damaged=False) from exc
    except UnicodeError as exc:
        raise UnreadableFileError(path, "the file is not UTF-8 text", damaged=True) from exc


def path_is_absent(path: Path) -> bool:
    """Return True only if *path* does not exist.

    Return False if it exists, or if Windows cannot say, such as for a file on a drive that
    answers with an error other than "not found".
    """
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False
