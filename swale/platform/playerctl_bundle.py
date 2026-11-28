"""playerctl for the AppImage: the AppImage carries its own playerctl (+ libplayerctl).

Swale always finds that copy while it runs. "Install" also copies it out of the AppImage into
Swale's managed bin folder with a small wrapper, so the "Now playing" track names keep working
the same way and other programs can use it; "Remove" deletes that copy again. On Arch, playerctl
is a normal package dependency instead.
"""
from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from swale.paths import managed_bin_dir

FILES_DIR = "playerctl-files"


def appdir() -> Path | None:
    d = os.environ.get("APPDIR")
    return Path(d) if d and Path(d).is_dir() else None


def bundled_binary() -> Path | None:
    d = appdir()
    if d and (d / "usr" / "bin" / "playerctl").exists():
        return d / "usr" / "bin" / "playerctl"
    return None


def bundled_libs() -> list[Path]:
    d = appdir()
    if not d:
        return []
    out = []
    for sub in ("usr/lib", "usr/lib/x86_64-linux-gnu", "usr/lib64"):
        out += sorted((d / sub).glob("libplayerctl*.so*")) if (d / sub).is_dir() else []
    return out


def command() -> tuple[str, dict | None] | None:
    """How to run playerctl: (program, extra env). The system / Swale-managed copy on PATH first,
    else the AppImage's own copy (with its library folder). None when there is none."""
    p = shutil.which("playerctl")
    if p:
        return p, None
    b = bundled_binary()
    if b:
        libdir = str(b.parent.parent / "lib")
        old = os.environ.get("LD_LIBRARY_PATH", "")
        return str(b), {"LD_LIBRARY_PATH": libdir + (os.pathsep + old if old else "")}
    return None


def installed_path() -> Path:
    return managed_bin_dir() / "playerctl"


def is_installed() -> bool:
    return installed_path().exists() and (managed_bin_dir() / FILES_DIR).is_dir()


def wrapper_text() -> str:
    files = managed_bin_dir() / FILES_DIR
    return ("#!/bin/sh\n# playerctl copied out of the Swale AppImage (Settings > playerctl).\n"
            f'export LD_LIBRARY_PATH="{files}${{LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}}"\n'
            f'exec "{files}/playerctl" "$@"\n')


def install() -> Path:
    src = bundled_binary()
    if not src:
        raise RuntimeError("This Swale has no bundled playerctl (only the AppImage carries one).")
    files = managed_bin_dir() / FILES_DIR
    shutil.rmtree(files, ignore_errors=True)
    files.mkdir(parents=True)
    shutil.copy2(src, files / "playerctl")
    for lib in bundled_libs():
        shutil.copy2(lib, files / lib.name, follow_symlinks=True)
    w = installed_path()
    w.write_text(wrapper_text())
    for p in (w, files / "playerctl"):
        p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return w


def remove() -> None:
    shutil.rmtree(managed_bin_dir() / FILES_DIR, ignore_errors=True)
    if installed_path().exists():
        installed_path().unlink()


def sync(wanted: bool) -> str:
    """Apply the Settings toggle; returns a status line."""
    if wanted:
        if not bundled_binary():
            return "Only the AppImage carries its own playerctl."
        install()
        return f"playerctl installed to {installed_path()}"
    if is_installed():
        remove()
        return "Removed Swale's playerctl copy."
    return ""
