"""Tests for the pyrung pin that each build writes into the workspace's pyproject.toml."""

from __future__ import annotations

import codecs
import os
from importlib.metadata import version
from pathlib import Path

import pytest

from clicknick.services.analysis_service import (
    _publish_generated_project,
    _regenerate_persisted_project,
)
from clicknick.services.project_workspace import generated_source_state_path
from clicknick.services.pyrung_pin import is_release, pin_pyrung, pinned_requirement
from clicknick.services.workspace_mirror import sync_workspace_to_mirror

#: The pyrung that ClickNick runs. Under make install-dev that is a development version,
#: which the build does not pin, so these tests then pin a release in its place.
PYRUNG = version("pyrung") if is_release(version("pyrung")) else "0.24.1"


@pytest.fixture(autouse=True)
def _installed_release(monkeypatch):
    monkeypatch.setattr("clicknick.services.pyrung_pin.installed_pyrung_version", lambda: PYRUNG)


#: A workspace file as pyrung 0.23 wrote it, with the user's own additions.
USER_PYPROJECT = """\
# The line 3 workspace
[project]
name = "plc-logic"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
    "pyrung>=0.23",   # the PLC library
    'numpy >= 2',
]

[dependency-groups]
dev = [
    "pytest>=8.3.5",
    "pyrung>=0.1",
]

[tool.pytest.ini_options]
addopts = "-q"   # keep it short
"""


def _staged(root: Path, pyproject: str | None = None) -> Path:
    """Return a generated project in *root*, with pyrung's scaffold *pyproject* if given."""
    source = root / "src" / "plc"
    source.mkdir(parents=True)
    (source / "main.py").write_text("generated\n", encoding="utf-8")
    if pyproject is not None:
        (root / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return root


def _workspace(root: Path, pyproject: bytes) -> Path:
    root.mkdir()
    (root / "pyproject.toml").write_bytes(pyproject)
    return root


def test_build_pins_pyrung_and_keeps_every_other_byte(tmp_path):
    persist = _workspace(tmp_path / "workspace", USER_PYPROJECT.encode())
    warnings: list[str] = []

    _publish_generated_project(_staged(tmp_path / "staged"), persist, on_warning=warnings.append)

    expected = USER_PYPROJECT.replace('"pyrung>=0.23",', f'"pyrung=={PYRUNG}",')
    assert (persist / "pyproject.toml").read_text(encoding="utf-8") == expected
    assert warnings == []


def test_build_leaves_an_exact_pin_unwritten(tmp_path):
    text = USER_PYPROJECT.replace('"pyrung>=0.23",', f'"pyrung == {PYRUNG}",')
    persist = _workspace(tmp_path / "workspace", text.encode())
    pyproject = persist / "pyproject.toml"
    os.utime(pyproject, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))

    _publish_generated_project(_staged(tmp_path / "staged"), persist)

    assert pyproject.read_text(encoding="utf-8") == text
    assert pyproject.stat().st_mtime_ns == 1_000_000_000_000_000_000


def test_build_leaves_a_pyrung_from_uv_sources_alone(tmp_path):
    text = (
        USER_PYPROJECT + '\n[tool.uv.sources]\nPyRung = { path = "../pyrung", editable = true }\n'
    )
    persist = _workspace(tmp_path / "workspace", text.encode())

    _publish_generated_project(_staged(tmp_path / "staged"), persist)

    assert (persist / "pyproject.toml").read_text(encoding="utf-8") == text


def test_new_workspace_gets_the_scaffold_pinned(tmp_path):
    scaffold = '[project]\nname = "plc-logic"\ndependencies = [\n    "pyrung>=0.1.0",\n]\n'
    persist = tmp_path / "workspace"

    _publish_generated_project(_staged(tmp_path / "staged", scaffold), persist)

    assert (persist / "pyproject.toml").read_text(encoding="utf-8") == scaffold.replace(
        "pyrung>=0.1.0", f"pyrung=={PYRUNG}"
    )


def test_build_keeps_crlf_line_endings(tmp_path):
    text = USER_PYPROJECT.replace("\n", "\r\n")
    persist = _workspace(tmp_path / "workspace", text.encode())

    _publish_generated_project(_staged(tmp_path / "staged"), persist)

    expected = text.replace('"pyrung>=0.23",', f'"pyrung=={PYRUNG}",')
    assert (persist / "pyproject.toml").read_bytes() == expected.encode()


def test_build_goes_on_and_warns_when_the_pin_cannot_be_written(tmp_path, monkeypatch):
    persist = _workspace(tmp_path / "workspace", USER_PYPROJECT.encode())
    replace = Path.replace

    def refuse_pin(self, target):
        if self.name.endswith(".clicknick-pin"):
            raise PermissionError(13, "Access is denied", str(target))
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", refuse_pin)
    warnings: list[str] = []

    _publish_generated_project(_staged(tmp_path / "staged"), persist, on_warning=warnings.append)

    assert (persist / "src" / "plc" / "main.py").read_text(encoding="utf-8") == "generated\n"
    assert generated_source_state_path(persist).is_file()
    assert (persist / "pyproject.toml").read_text(encoding="utf-8") == USER_PYPROJECT
    assert list(persist.glob("*.clicknick-pin")) == []
    (warning,) = warnings
    assert "could not set the pyrung entry" in warning
    assert f'"pyrung=={PYRUNG}"' in warning
    assert "Access is denied" in warning


def test_build_warns_about_a_pyproject_that_is_not_toml(tmp_path, monkeypatch):
    def generate(_csv_dir, *, output_dir, **_kwargs):
        (output_dir / "src" / "plc").mkdir(parents=True)
        (output_dir / "src" / "plc" / "main.py").write_text("generated\n", encoding="utf-8")

    monkeypatch.setattr("pyrung.click.ladder_to_pyrung_project", generate)
    persist = _workspace(tmp_path / "workspace", b"[project\n")
    csv_dir = tmp_path / "csv"
    csv_dir.mkdir()
    warnings: list[str] = []

    _regenerate_persisted_project(
        csv_dir, None, persist, analog_inputs=frozenset(), on_warning=warnings.append
    )

    assert (persist / "src" / "plc" / "main.py").is_file()
    assert (persist / "pyproject.toml").read_bytes() == b"[project\n"
    (warning,) = warnings
    assert str(persist / "pyproject.toml") in warning


def test_pyproject_without_a_pyrung_dependency_stays_as_it_is(tmp_path):
    text = '[project]\nname = "plc-logic"\ndependencies = ["numpy"]\n'
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(text, encoding="utf-8")

    assert pin_pyrung(pyproject, "1.2.3") is False
    assert pyproject.read_text(encoding="utf-8") == text


def test_missing_pyproject_is_not_created(tmp_path):
    assert pin_pyrung(tmp_path / "pyproject.toml", "1.2.3") is False
    assert not (tmp_path / "pyproject.toml").exists()


@pytest.mark.parametrize(
    ("requirement", "pinned"),
    [
        ("pyrung>=0.23", "pyrung==1.2.3"),
        ("pyrung", "pyrung==1.2.3"),
        ("PyRung ~= 0.23", "pyrung==1.2.3"),
        ("pyrung[circuitpy]>=0.23", "pyrung[circuitpy]==1.2.3"),
        ("pyrung>=0.23 ; sys_platform == 'win32'", "pyrung==1.2.3; sys_platform == 'win32'"),
        ("pyrung==1.2.3", None),
        ("pyrung == 1.2.3", None),
        ("pyrung @ git+https://example.com/plc/pyrung", None),
        ("pyrung-tools>=1", None),
        ("numpy", None),
    ],
)
def test_pinned_requirement(requirement, pinned):
    assert pinned_requirement(requirement, "1.2.3") == pinned


def test_a_literal_string_entry_stays_a_literal_string(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[project]\ndependencies = ['pyrung>=0.23']\n", encoding="utf-8")

    assert pin_pyrung(pyproject, "1.2.3") is True
    assert pyproject.read_text(encoding="utf-8") == "[project]\ndependencies = ['pyrung==1.2.3']\n"


@pytest.mark.parametrize(
    "dev_version",
    ["0.24.2.dev3+g1a2b3c4", "0.24.2.dev3", "0.25.0rc1", "0.24.1.post1", "0.24.1+local"],
)
def test_build_with_a_pyrung_that_is_not_a_release_leaves_the_pin_alone(
    tmp_path, monkeypatch, dev_version
):
    """With the sibling checkouts of make install-dev, PyPI has no such version to pin."""
    monkeypatch.setattr(
        "clicknick.services.pyrung_pin.installed_pyrung_version", lambda: dev_version
    )
    persist = _workspace(tmp_path / "workspace", USER_PYPROJECT.encode())
    warnings: list[str] = []

    _publish_generated_project(_staged(tmp_path / "staged"), persist, on_warning=warnings.append)

    assert (persist / "pyproject.toml").read_text(encoding="utf-8") == USER_PYPROJECT
    assert warnings == []


@pytest.mark.parametrize(
    ("candidate", "release"),
    [
        ("0.24.1", True),
        ("1.0", True),
        ("2", True),
        ("0.24.2.dev3+g1a2b3c4", False),
        ("0.25.0a1", False),
        ("0.25.0rc1", False),
        ("0.24.1.post1", False),
        ("0.24.1+local", False),
        ("1!0.24.1", False),
        ("0.24.1\n", False),
    ],
)
def test_is_release(candidate, release):
    assert is_release(candidate) is release


def test_build_keeps_a_utf8_byte_order_mark(tmp_path):
    persist = _workspace(tmp_path / "workspace", codecs.BOM_UTF8 + USER_PYPROJECT.encode())
    warnings: list[str] = []

    _publish_generated_project(_staged(tmp_path / "staged"), persist, on_warning=warnings.append)

    expected = USER_PYPROJECT.replace('"pyrung>=0.23",', f'"pyrung=={PYRUNG}",')
    assert (persist / "pyproject.toml").read_bytes() == codecs.BOM_UTF8 + expected.encode()
    assert warnings == []


def test_build_that_cannot_replace_the_source_leaves_the_pin_as_it_was(tmp_path, monkeypatch):
    """The pin and the generated code change together, or neither changes."""
    persist = _workspace(tmp_path / "workspace", USER_PYPROJECT.encode())

    def fail(_pairs):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr("clicknick.services.project_workspace._replace_trees", fail)

    with pytest.raises(PermissionError):
        _publish_generated_project(_staged(tmp_path / "staged"), persist)

    assert (persist / "pyproject.toml").read_text(encoding="utf-8") == USER_PYPROJECT


def test_build_goes_on_and_warns_after_any_error_in_the_pin(tmp_path, monkeypatch):
    def fail(_pyproject, _version):
        raise RuntimeError("tomlkit broke")

    monkeypatch.setattr("clicknick.services.pyrung_pin.pin_pyrung", fail)
    persist = _workspace(tmp_path / "workspace", USER_PYPROJECT.encode())
    warnings: list[str] = []

    _publish_generated_project(_staged(tmp_path / "staged"), persist, on_warning=warnings.append)

    assert generated_source_state_path(persist).is_file()
    (warning,) = warnings
    assert "tomlkit broke" in warning


def test_sync_to_a_mirror_pins_the_mirrors_pyrung(tmp_path):
    source = _staged(tmp_path / "active")
    mirror = _workspace(tmp_path / "Example Workspace", USER_PYPROJECT.encode())

    sync_workspace_to_mirror(source, mirror)

    expected = USER_PYPROJECT.replace('"pyrung>=0.23",', f'"pyrung=={PYRUNG}",')
    assert (mirror / "pyproject.toml").read_text(encoding="utf-8") == expected
