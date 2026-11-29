"""Add-on system: drop a module into ~/.config/swale/addons/ to get a new tab.

Minimal add-on (~/.config/swale/addons/hello.py):

    from swale.addons import SwaleAddon
    from PySide6.QtWidgets import QLabel

    class Hello(SwaleAddon):
        name = "Hello"
        icon = "help-about"          # freedesktop icon name (optional)
        def create_widget(self, ctx):
            return QLabel("Hi from an add-on!")

A package folder with __init__.py works too. Broken add-ons are skipped and
reported in the log; they never stop Swale from starting.
"""
from __future__ import annotations

import importlib.util
import inspect
import sys
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from swale.paths import addons_dir

API_VERSION = 1


@dataclass
class AddonContext:
    """What an add-on gets: settings, logging, tool info, and the main window."""
    settings: Any
    tools: Any = None
    window: Any = None
    log: Any = print
    extras: dict = field(default_factory=dict)


class SwaleAddon:
    name: str = "Add-on"
    icon: str = "application-x-addon"
    description: str = ""
    api_version: int = API_VERSION
    order: int = 100

    def create_widget(self, ctx: AddonContext):  # -> QWidget
        raise NotImplementedError

    def on_close(self) -> None:
        """Called when Swale quits (stop threads, save state)."""

    def notes_dir(self):  # -> Path | None
        """Folder of Markdown pages (*.md) this add-on adds to Swale's manual (Notes).

        Pages may start with front matter (title / order / summary) and use inline HTML and
        <!-- windows --> / <!-- linux --> blocks; see swale.core.markdown. None = no pages."""
        return None


@dataclass
class LoadResult:
    addons: list[SwaleAddon]
    errors: list[str]


def _import_path(path: Path):
    mod_name = f"swale_addon_{path.stem}"
    target = path / "__init__.py" if path.is_dir() else path
    spec = importlib.util.spec_from_file_location(mod_name, target,
                                                  submodule_search_locations=[str(path)] if path.is_dir() else None)
    if not spec or not spec.loader:
        raise ImportError(f"Can't load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def discover_addons(folder: Path | None = None) -> LoadResult:
    folder = folder or addons_dir()
    found: list[SwaleAddon] = []
    errors: list[str] = []
    if not folder.exists():
        return LoadResult(found, errors)
    for path in sorted(folder.iterdir()):
        if path.name.startswith(("_", ".")):
            continue
        if not ((path.is_file() and path.suffix == ".py") or (path.is_dir() and (path / "__init__.py").exists())):
            continue
        try:
            mod = _import_path(path)
            classes = [c for _, c in inspect.getmembers(mod, inspect.isclass)
                       if issubclass(c, SwaleAddon) and c is not SwaleAddon and c.__module__ == mod.__name__]
            explicit = getattr(mod, "ADDONS", None)
            for cls in (explicit or classes):
                inst = cls() if inspect.isclass(cls) else cls
                if getattr(inst, "api_version", 1) > API_VERSION:
                    errors.append(f"{path.name}: needs a newer Swale (API {inst.api_version}).")
                    continue
                found.append(inst)
        except Exception:  # noqa: BLE001
            errors.append(f"{path.name}: {traceback.format_exc(limit=3).strip().splitlines()[-1]}")
    found.sort(key=lambda a: (a.order, a.name))
    return LoadResult(found, errors)
