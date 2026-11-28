"""'Sign in with Firefox (Swale profile)': a private Firefox profile only Swale uses.

Swale opens Firefox with its own profile folder; you sign in to YouTube (or any site)
there once, and the Downloader reads that profile's cookies with
``--cookies-from-browser firefox:<profile>``. Your normal browser profile is never
touched, and it works while Chrome/Edge keep their own cookies locked/encrypted.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from swale.paths import firefox_profile_dir
from swale.platform.base import popen_flags

LOGIN_URL = "https://accounts.google.com/ServiceLogin?service=youtube&continue=https://www.youtube.com/"


def find_firefox() -> str | None:
    for name in ("firefox", "firefox-esr", "firefox-developer-edition", "librewolf"):
        p = shutil.which(name)
        if p:
            return p
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     os.environ.get("LOCALAPPDATA", "")):
            if base:
                exe = Path(base) / "Mozilla Firefox" / "firefox.exe"
                if exe.exists():
                    return str(exe)
    return None


def profile_ready() -> bool:
    """True once Firefox has written cookies into Swale's profile."""
    return (firefox_profile_dir() / "cookies.sqlite").exists()


def login_command(url: str = LOGIN_URL, firefox: str | None = None) -> list[str]:
    ff = firefox or find_firefox()
    if not ff:
        raise RuntimeError("Firefox isn't installed. Install Firefox, or choose another browser under "
                           "Browser cookies.")
    prof = firefox_profile_dir()
    prof.mkdir(parents=True, exist_ok=True)
    return [ff, "-no-remote", "-profile", str(prof), url]


def open_login(url: str = LOGIN_URL) -> list[str]:
    cmd = login_command(url)
    kw = popen_flags()
    if os.name == "posix":
        kw["start_new_session"] = True
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
    return cmd


def forget_login() -> bool:
    """Delete Swale's Firefox profile (signs Swale out everywhere)."""
    prof = firefox_profile_dir()
    if prof.exists():
        shutil.rmtree(prof, ignore_errors=True)
        return True
    return False
