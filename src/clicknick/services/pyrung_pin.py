"""Pin the workspace's pyrung dependency to the pyrung that ClickNick runs.

pyrung writes the workspace's ``pyproject.toml`` once, with ``pyrung>=<version>``, and a
build never replaces that file. The code that a build generates is written for the pyrung
that ClickNick imports. So after each build, ClickNick sets the pyrung entry in the file's
``[project] dependencies`` to ``pyrung==<that version>``. Then ``uv sync`` in the workspace
installs the pyrung that the code was generated for.
"""

from __future__ import annotations

import codecs
import re
import tempfile
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

import tomlkit
from tomlkit.items import String, StringType

#: A PEP 508 requirement split into its name, its extras, its version part and its marker.
#: A requirement with a URL (``name @ url``) keeps the URL in the version part.
_REQUIREMENT = re.compile(
    r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*"
    r"(?P<extras>\[[^\]]*\])?\s*"
    r"(?P<version>[^;]*?)\s*"
    r"(?:;\s*(?P<marker>.*?))?\s*$"
)

#: The release segment of a version and nothing else. ``packaging`` would parse versions
#: too, but ClickNick does not depend on it at run time.
_RELEASE = re.compile(r"\d+(?:\.\d+)*")


def is_release(pyrung_version: str) -> bool:
    """Return True if *pyrung_version* is a release, such as ``0.24.1``.

    A version with a dev, pre or post segment, an epoch or a local ``+...`` part is not.
    """
    return _RELEASE.fullmatch(pyrung_version) is not None


def _normalized(name: str) -> str:
    """Return the PEP 503 form of the package *name*."""
    return re.sub(r"[-_.]+", "-", name).lower()


def installed_pyrung_version() -> str:
    """Return the version of the pyrung that ClickNick imports."""
    return version("pyrung")


def pinned_requirement(requirement: str, pyrung_version: str) -> str | None:
    """Return *requirement* with its version set to ``==pyrung_version``.

    Return None if *requirement* does not name pyrung, if it names pyrung by a URL, or if
    it already requires exactly *pyrung_version*. The result keeps the extras and the
    marker of *requirement*.
    """
    match = _REQUIREMENT.match(requirement)
    if match is None or _normalized(match["name"]) != "pyrung":
        return None
    specifier = match["version"]
    if specifier.startswith("@"):
        return None
    if re.sub(r"\s+", "", specifier) == f"=={pyrung_version}":
        return None
    pinned = f"pyrung{match['extras'] or ''}=={pyrung_version}"
    if match["marker"]:
        pinned += f"; {match['marker']}"
    return pinned


def _has_uv_source(document: tomlkit.TOMLDocument) -> bool:
    """Return True if ``[tool.uv.sources]`` in *document* names pyrung."""
    sources: object = document
    for key in ("tool", "uv", "sources"):
        if not isinstance(sources, dict):
            return False
        sources = sources.get(key)
    return isinstance(sources, dict) and any(_normalized(name) == "pyrung" for name in sources)


def pin_pyrung(pyproject: Path, pyrung_version: str) -> bool:
    """Set each pyrung entry in the dependencies of *pyproject* to ``pyrung==pyrung_version``.

    Return True if the file was written. Every other byte of the file stays as it was.

    Leave the file alone, and return False, in these cases:

    - *pyrung_version* is not a release (``is_release``). The pyrung that ClickNick runs
      is then a development install, and PyPI does not have that version.
    - The file does not exist.
    - ``[tool.uv.sources]`` names pyrung. A developer then installs pyrung from a folder
      or a git checkout.
    - ``[project] dependencies`` has no pyrung entry. The user removed the one that pyrung
      wrote.
    - Each pyrung entry already requires exactly *pyrung_version*, or names pyrung by a URL.

    Raise ``OSError`` if the file cannot be read or written, and ``ValueError`` if it is
    not UTF-8 or not TOML. A UTF-8 byte order mark at the start of the file stays there.
    """
    if not is_release(pyrung_version):
        return False
    try:
        raw = pyproject.read_bytes()
    except FileNotFoundError:
        return False
    bom = codecs.BOM_UTF8 if raw.startswith(codecs.BOM_UTF8) else b""
    document = tomlkit.parse(raw[len(bom) :].decode("utf-8"))
    if _has_uv_source(document):
        return False
    project = document.get("project")
    dependencies = project.get("dependencies") if isinstance(project, dict) else None
    if not isinstance(dependencies, list):
        return False

    changed = False
    for index, entry in enumerate(dependencies):
        if not isinstance(entry, str):
            continue
        pinned = pinned_requirement(entry, pyrung_version)
        if pinned is None:
            continue
        literal = isinstance(entry, String) and entry.type is StringType.SLL
        dependencies[index] = tomlkit.string(pinned, literal=literal)
        changed = True
    if not changed:
        return False

    # Write a file beside it and move that file into place, so that a failed write never
    # leaves half a pyproject.toml. Each write has a file name of its own, so two writers
    # never write into the same file.
    staging: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=pyproject.parent,
            prefix=f".{pyproject.name}.",
            suffix=".clicknick-pin",
            delete=False,
        ) as stream:
            staging = Path(stream.name)
            stream.write(bom + tomlkit.dumps(document).encode("utf-8"))
        staging.replace(pyproject)
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)
    return True


def pin_workspace_pyrung(folder: Path, on_warning: Callable[[str], None] | None) -> None:
    """Set the pyrung entry in the pyproject.toml of the workspace *folder* (``pin_pyrung``).

    The version is that of the pyrung that ClickNick imports. If the pin fails for any
    reason, call *on_warning* with the reason and return. A pin never stops a build.
    """
    pyproject = folder / "pyproject.toml"
    pyrung_version = None
    try:
        pyrung_version = installed_pyrung_version()
        pin_pyrung(pyproject, pyrung_version)
    except Exception as exc:  # A failed pin must not fail the build
        if on_warning is not None:
            on_warning(pin_failure_text(pyproject, pyrung_version, exc))


def pin_failure_text(pyproject: Path, pyrung_version: str | None, error: Exception) -> str:
    """Return the build warning for a pin of *pyproject* that failed with *error*.

    *pyrung_version* is None if ClickNick could not read the version of its own pyrung.
    """
    text = (
        f"ClickNick could not set the pyrung entry in {pyproject}: {error}\n"
        "Until it can, uv sync in the workspace may install a pyrung that the generated code "
        "was not written for."
    )
    if pyrung_version:
        text += f' Fix the file, or set the entry to "pyrung=={pyrung_version}" yourself.'
    return text
