"""Where the Simulator saves a recording of the simulation.

pyrung's ``record save`` writes a recording as a ``.rec`` text file. The workspace's
``tests/conftest.py`` loads pyrung's pytest plugin, and the plugin replays each ``.rec`` file
that pytest collects as a test. A build of the workspace never replaces ``tests/``, so a
recording saved there stays until the user deletes it.
"""

from __future__ import annotations

from pathlib import Path

from .workspace_mirror import WINDOWS_REFUSED_CHARACTERS, is_device_name

#: The suffix of a recording. pyrung's pytest plugin collects every file with this suffix.
RECORDING_SUFFIX = ".rec"

#: The folder of the recordings, relative to the workspace.
RECORDINGS_DIR = Path("tests")


def recording_file_stem(name: str) -> str:
    """Return *name* as the start of a file name that Windows accepts.

    A user names a recording in the Console with ``record <name>``, and the name may hold
    any character but a space. Replace each character that Windows refuses with ``_``, and
    remove dots at the end. Windows keeps a name such as ``con`` or ``con.x`` for a device,
    so add ``_`` before the first dot of such a name.
    """
    stem = "".join(
        "_" if char in WINDOWS_REFUSED_CHARACTERS or ord(char) < 32 else char for char in name
    ).rstrip(".")
    if is_device_name(stem):
        head, dot, rest = stem.partition(".")
        stem = f"{head}_{dot}{rest}"
    return stem or "_"


def free_recording_path(project_dir: Path, name: str) -> Path:
    """Return a path for the recording *name* in *project_dir* that no file has yet.

    The path is in the workspace's ``tests/`` folder, or in *project_dir* itself if that folder
    is missing. The file name starts with :func:`recording_file_stem`. If ``<name>.rec``
    exists, add ``-2``, then ``-3`` and so on.
    """
    folder = project_dir / RECORDINGS_DIR
    if not folder.is_dir():
        folder = project_dir
    stem = recording_file_stem(name)
    path = folder / f"{stem}{RECORDING_SUFFIX}"
    number = 1
    while path.exists():
        number += 1
        path = folder / f"{stem}-{number}{RECORDING_SUFFIX}"
    return path
