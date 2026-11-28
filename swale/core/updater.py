"""yt-dlp management (system vs Swale-managed copy) and app update check.

* System yt-dlp: whatever is on PATH (pacman/AUR/pip). Updated by the OS.
* Managed yt-dlp: a standalone binary Swale downloads into
  ~/.local/share/swale/bin (or %LOCALAPPDATA%\\swale\\bin on Windows). This is
  what AppImage / Windows users rely on, and what the one-click button updates.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from swale import __version__
from swale.paths import managed_bin_dir
from swale.platform.base import popen_flags, system_which
from swale.platform.pkg import install_command

YTDLP_RELEASES = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
USER_AGENT = f"Swale/{__version__}"


def _asset_name() -> str:
    if sys.platform == "win32":
        return "yt-dlp.exe"
    if sys.platform == "darwin":
        return "yt-dlp_macos"
    import platform
    return "yt-dlp_linux_aarch64" if platform.machine() in ("aarch64", "arm64") else "yt-dlp_linux"


def managed_ytdlp_path() -> Path:
    return managed_bin_dir() / ("yt-dlp.exe" if sys.platform == "win32" else "yt-dlp")


def ytdlp_version(path: str | Path | None) -> str | None:
    if not path or not Path(path).exists():
        return None
    try:
        r = subprocess.run([str(path), "--version"], capture_output=True, text=True, timeout=30,
                           **popen_flags())
        return r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def _vkey(v: str | None) -> tuple:
    if not v:
        return ()
    out = []
    for p in v.replace("-", ".").split("."):
        out.append(int(p) if p.isdigit() else 0)
    return tuple(out)


def is_newer(a: str | None, b: str | None) -> bool:
    return _vkey(a) > _vkey(b)


@dataclass
class YtdlpChoice:
    path: str | None
    version: str | None
    origin: str  # "system" | "managed" | ""
    system_version: str | None = None
    managed_version: str | None = None


def resolve_ytdlp(source: str = "auto") -> YtdlpChoice:
    """source: 'auto' (newest of the two), 'system' or 'managed'.

    On Windows the "system" copy is normally the yt-dlp.exe bundled in Swale's bin/ folder;
    the managed copy lives in %LOCALAPPDATA%\\swale\\bin (Settings > Update yt-dlp)."""
    sys_path = system_which("yt-dlp")
    man_path = managed_ytdlp_path()
    sv = ytdlp_version(sys_path)
    mv = ytdlp_version(man_path) if man_path.exists() else None
    if source == "managed" and mv:
        pick = (str(man_path), mv, "managed")
    elif source == "system" and sv:
        pick = (sys_path, sv, "system")
    elif mv and (not sv or not is_newer(sv, mv)):   # newest wins; a tie goes to Swale's own copy
        pick = (str(man_path), mv, "managed")
    elif sv:
        pick = (sys_path, sv, "system")
    elif mv:
        pick = (str(man_path), mv, "managed")
    else:
        pick = (None, None, "")
    return YtdlpChoice(*pick, system_version=sv, managed_version=mv)


def _get_json(url: str, timeout: float = 15) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def latest_ytdlp_release() -> tuple[str, str]:
    """(version tag, download url) of the newest stable yt-dlp."""
    data = _get_json(YTDLP_RELEASES)
    name = _asset_name()
    for a in data.get("assets", []):
        if a.get("name") == name:
            return data.get("tag_name", ""), a["browser_download_url"]
    raise RuntimeError(f"No '{name}' asset in the latest yt-dlp release.")


def install_managed_ytdlp(progress=None) -> str:
    """Download/refresh the managed yt-dlp. Returns the installed version."""
    tag, url = latest_ytdlp_release()
    dest = managed_ytdlp_path()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    fd, tmp = tempfile.mkstemp(dir=str(dest.parent), prefix=".yt-dlp-")
    try:
        with urllib.request.urlopen(req, timeout=60) as r, os.fdopen(fd, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(int(done * 100 / total))
        os.chmod(tmp, os.stat(tmp).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        if not ytdlp_version(tmp):
            raise RuntimeError("Downloaded yt-dlp doesn't run on this system.")
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return ytdlp_version(dest) or tag


def update_ytdlp(source: str = "auto", progress=None) -> str:
    """One-click update. Returns a short human message."""
    choice = resolve_ytdlp(source)
    try:
        latest, _ = latest_ytdlp_release()
    except Exception as e:  # noqa: BLE001
        return f"Couldn't reach GitHub to check for updates ({e})."
    current = choice.managed_version if source == "managed" else choice.version
    if current and not is_newer(latest, current):
        return f"yt-dlp is already up to date ({current}, {choice.origin or source})."
    if source == "system":
        hint = install_command("yt-dlp", upgrade=True) or (
            "a new Swale release" if sys.platform == "win32" else "your package manager")
        return (f"A newer yt-dlp ({latest}) exists. Update the system copy with: {hint} "
                f"- or switch Settings > yt-dlp to 'Auto' and press Update again to use Swale's own copy.")
    v = install_managed_ytdlp(progress)
    return f"Installed Swale's own yt-dlp {v} (used automatically while it's the newest)."


def check_app_update(repo: str | None = None) -> tuple[str, str] | None:
    """(latest_version, release_url) if a newer Swale exists, else None."""
    from swale.core.app_update import check_for_update
    info = check_for_update(repo)
    return (info.latest, info.url) if info.status == "update" else None
