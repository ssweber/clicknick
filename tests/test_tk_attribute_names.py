"""No Tk widget class of ClickNick stores an attribute under a name that Tk itself uses."""

from __future__ import annotations

import ast
import importlib
import inspect
import pkgutil
import textwrap
import tkinter as tk

import clicknick


def _widget_classes() -> list[type]:
    found: dict[str, type] = {}
    for module_info in pkgutil.walk_packages(clicknick.__path__, "clicknick."):
        module = importlib.import_module(module_info.name)
        for _name, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ == module.__name__ and issubclass(cls, tk.Misc):
                found[f"{cls.__module__}.{cls.__qualname__}"] = cls
    return list(found.values())


def _assigned_names(cls: type) -> set[str]:
    """Return each name that the class's own code assigns as ``self.<name>``."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(cls)))
    names: set[str] = set()
    for node in ast.walk(tree):
        targets = (
            node.targets
            if isinstance(node, ast.Assign)
            else [node.target]
            if isinstance(node, ast.AnnAssign | ast.AugAssign)
            else []
        )
        for target in targets:
            if (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
            ):
                names.add(target.attr)
    return names


def test_no_widget_attribute_hides_a_tk_method() -> None:
    # Review Changes once kept its Options menu as self._options. That hid tk.Misc._options,
    # so every Tk call with options on the window failed, and Copy Diff did nothing.
    classes = _widget_classes()
    assert classes
    clashes = []
    for cls in classes:
        tk_names = {
            name
            for base in cls.__mro__
            if base.__module__.startswith("tkinter")
            for name in vars(base)
        }
        clashes += [f"{cls.__qualname__}.{name}" for name in _assigned_names(cls) & tk_names]
    # Tk's own attributes that a widget is meant to set
    allowed = {"master", "children", "widgetName", "tk", "_w", "_name"}
    assert [c for c in clashes if c.rsplit(".", 1)[1] not in allowed] == []
