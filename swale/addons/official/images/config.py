"""The add-on's own setup file: which ComfyUI to run and how (<data>/swale/addons/images/engine.json).

Kept apart from Swale's settings.json so the add-on's self-test (a separate Python) and the
Add-ons tab can read it without the main window.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from swale.paths import addon_runtime_dir, data_dir

from .locate import ComfyInstall

DEFAULT_PORT = 8188


def runtime_dir() -> Path:
    return addon_runtime_dir("images")


def path() -> Path:
    return runtime_dir() / "engine.json"


def private_root() -> Path:
    """Swale's own ComfyUI copy (code only - your models live in private_data())."""
    return runtime_dir() / "ComfyUI"


def private_pylib() -> Path:
    return runtime_dir() / "pylib"


def private_data() -> Path:
    """Models, outputs and ComfyUI's user settings for the private copy. Removing the add-on
    keeps this folder, so model files you put there survive a reinstall."""
    return data_dir() / "ai-images"


def load() -> dict:
    try:
        d = json.loads(path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(d: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def update(**kw) -> dict:
    d = load()
    d.update(kw)
    save(d)
    return d


def install() -> ComfyInstall | None:
    d = load().get("install")
    return ComfyInstall.from_dict(d) if isinstance(d, dict) and d.get("root") else None


def py_tag() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}"


def problem() -> str:
    """Why the configured ComfyUI can't run ("" = looks fine)."""
    inst = install()
    if not inst:
        return "AI Images isn't set up yet - press Install in the Add-ons tab."
    root = Path(inst.root)
    if not (root / "main.py").is_file():
        return f"ComfyUI isn't in {root} any more. Set it up again in the Add-ons tab."
    if inst.kind == "private":
        marker = private_pylib() / ".swale-python"
        try:
            if marker.read_text().strip() != py_tag():
                return "Python was updated - reinstall AI Images in the Add-ons tab to refresh its packages."
        except OSError:
            return "Swale's ComfyUI copy wasn't finished installing - press Install in the Add-ons tab."
        return ""
    if not inst.python or not Path(inst.python).exists():
        return (f"Swale can't find the Python that runs the ComfyUI in {root}. Choose it in the Add-ons tab "
                "(AI Images → Change ComfyUI…).")
    return ""
