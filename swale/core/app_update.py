"""Swale self-update: detect how Swale was installed and update the right way.

* aur      -> show `paru -Syu swale` / `yay -Syu swale` and run it in a terminal
              (the terminal asks for the password, never Swale).
* appimage -> a small core update (swale-core-<ver>-rt<N>.zip, just Swale's code) when the
              release has one for this bundle, else download the new .AppImage next to the
              old one, verify, swap, restart.
* windows  -> the same small core update when possible, else download the setup .exe and run it.
* source   -> point at the release page / `git pull`.
Checks go through swale.core.netcache: answers are reused for 15 minutes and GitHub's rate
limit is respected, so pressing Check repeatedly never hammers GitHub.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import swale
from swale import AUR_PACKAGE, __version__
from swale.platform.base import popen_flags

USER_AGENT = f"Swale/{__version__}"
TERMINALS = ["konsole", "alacritty", "kitty", "gnome-terminal", "xfce4-terminal", "xterm"]


def github_repo() -> str | None:
    return os.environ.get("SWALE_GITHUB_REPO") or swale.GITHUB_REPO


def _vkey(v: str) -> tuple:
    out = []
    for p in v.lstrip("vV").replace("-", ".").split("."):
        out.append(int(p) if p.isdigit() else 0)
    return tuple(out)


def is_newer(a: str, b: str) -> bool:
    return _vkey(a) > _vkey(b)


def install_method() -> str:
    if os.environ.get("APPIMAGE"):
        return "appimage"
    if sys.platform == "win32":
        return "windows"
    here = Path(swale.__file__).resolve()
    if str(here).startswith("/usr/") and shutil.which("pacman"):
        return "aur"
    return "source"


def aur_helper() -> str | None:
    for h in ("paru", "yay"):
        if shutil.which(h):
            return h
    return None


def aur_update_command() -> str:
    h = aur_helper()
    return f"{h} -Syu {AUR_PACKAGE}" if h else f"sudo pacman -Syu {AUR_PACKAGE}"


def find_terminal() -> str | None:
    pref = os.environ.get("TERMINAL")
    if pref and shutil.which(pref):
        return pref
    for t in TERMINALS:
        if shutil.which(t):
            return t
    return None


def terminal_command(term: str, command: str) -> list[str]:
    """Argv that opens `term` running `command`, then waits for Enter."""
    script = f"{command}; echo; read -r -p 'Done - press Enter to close.' _"
    name = Path(term).name
    if name == "gnome-terminal":
        return [term, "--", "bash", "-c", script]
    if name == "xfce4-terminal":
        return [term, "-x", "bash", "-c", script]
    if name == "kitty":
        return [term, "bash", "-c", script]
    # konsole, alacritty, xterm and most others
    return [term, "-e", "bash", "-c", script]


def run_in_terminal(command: str) -> str:
    term = find_terminal()
    if not term:
        raise RuntimeError("No terminal app found. Copy the command and run it yourself.")
    subprocess.Popen(terminal_command(term, command), start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return term


@dataclass
class UpdateInfo:
    status: str                 # update | current | unpublished | error
    message: str
    latest: str = ""
    url: str = ""
    method: str = field(default_factory=install_method)
    assets: list[dict] = field(default_factory=list)
    body: str = ""
    core_asset: dict | None = None     # small core update for this bundle (AppImage / Windows)

    @property
    def core_size(self) -> int:
        return int((self.core_asset or {}).get("size") or 0)


def _get_json(url: str, timeout: float = 15) -> dict:
    from swale.core import netcache
    return netcache.get_json(url, {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"},
                             timeout=timeout)


def check_for_update(repo: str | None = None, fetch=_get_json) -> UpdateInfo:
    repo = repo or github_repo()
    if not repo:
        return UpdateInfo("unpublished", "Update checks will switch on once Swale is published. "
                                         f"You're on version {__version__}.")
    try:
        data = fetch(f"https://api.github.com/repos/{repo}/releases/latest")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return UpdateInfo("unpublished", f"No Swale releases have been published yet. "
                                             f"You're on version {__version__}.")
        return UpdateInfo("error", f"GitHub answered with an error ({e.code}). Try again later.")
    except (OSError, ValueError) as e:
        from swale.core.netcache import CoolingDown
        if isinstance(e, CoolingDown):
            return UpdateInfo("error", f"GitHub asked Swale to slow down. {str(e).split(' - ')[-1].capitalize()}.")
        return UpdateInfo("error", f"Couldn't reach GitHub ({e}). Check your connection and try again.")
    if not isinstance(data, dict):
        return UpdateInfo("error", "GitHub sent an answer Swale didn't understand. Try again later.")
    tag = str(data.get("tag_name") or "").lstrip("vV")
    if not tag:
        return UpdateInfo("unpublished", "No Swale releases have been published yet.")
    info = UpdateInfo("current", f"You're up to date (Swale {__version__}).", latest=tag,
                      url=data.get("html_url", ""), assets=[a for a in (data.get("assets") or []) if isinstance(a, dict)], body=data.get("body") or "")
    if is_newer(tag, __version__):
        info.status = "update"
        info.message = f"Swale {tag} is available (you have {__version__})."
        if info.method in ("appimage", "windows"):
            from swale.core import core_update
            if core_update.supported():
                info.core_asset = core_update.find_core_asset(info.assets, tag)
    return info


def update_core(info: UpdateInfo, progress=None) -> str:
    """Download, verify and install the small core update. Takes effect after a restart."""
    from swale.core import core_update
    a = info.core_asset
    if not a:
        raise RuntimeError("This release has no small update for your Swale - use the full download.")
    with tempfile.TemporaryDirectory(prefix="swale-core-") as td:
        dest = Path(td) / a["name"]
        _download(a["browser_download_url"], dest, progress)
        size = a.get("size")
        if size and dest.stat().st_size != size:
            raise RuntimeError("Download was incomplete - please try again.")
        want = _expected_sha(info.assets, a["name"])
        if not want:
            raise RuntimeError("The release has no checksum for the core update - use the full download.")
        if _sha256(dest) != want:
            raise RuntimeError("Checksum mismatch - the update was not installed.")
        return core_update.install_package(dest, expect_version=info.latest)


# ---- downloads -----------------------------------------------------------
def _download(url: str, dest: Path, progress=None) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(512 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(min(99, int(done * 100 / total)))
    if total and done != total:            # the connection dropped part-way
        raise RuntimeError("Download was incomplete - please try again.")
    if progress:
        progress(100)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _is_sha(s: str) -> bool:
    return len(s) == 64 and all(c in "0123456789abcdef" for c in s.lower())


def parse_sha_list(text: str, name: str, single_ok: bool = False) -> str | None:
    """The checksum for `name` in a `sha256sum` style list. A bare checksum line only counts in
    a file made for exactly this download (<name>.sha256), never in a SHA256SUMS list."""
    for line in text.splitlines():
        parts = line.split()
        if not parts or not _is_sha(parts[0]):
            continue
        if len(parts) == 1 and single_ok:
            return parts[0].lower()
        if len(parts) >= 2 and parts[-1].lstrip("*").split("/")[-1] == name:
            return parts[0].lower()
    return None


def _expected_sha(assets: list[dict], name: str) -> str | None:
    """Look for <name>.sha256 (first) or SHA256SUMS among the release assets."""
    order = (f"{name}.sha256", "SHA256SUMS", "sha256sums.txt", "SHA256SUMS.txt")
    found = sorted((a for a in assets if a.get("name", "") in order), key=lambda a: order.index(a["name"]))
    for a in found:
        try:
            req = urllib.request.Request(a["browser_download_url"], headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=20) as r:
                text = r.read(1 << 20).decode(errors="replace")
        except (OSError, KeyError, ValueError):
            continue
        want = parse_sha_list(text, name, single_ok=(a["name"] == f"{name}.sha256"))
        if want:
            return want
    return None


def pick_asset(assets: list[dict], method: str) -> dict | None:
    arch = platform.machine().lower()
    arch_alias = {"amd64": "x86_64", "arm64": "aarch64"}.get(arch, arch)
    if method == "appimage":
        cands = [a for a in assets if a.get("name", "").endswith(".AppImage")]
        for a in cands:
            if arch_alias in a["name"]:
                return a
        return cands[0] if cands else None
    if method == "windows":            # the setup .exe (0.5 has no portable zip any more)
        for suffix in (".exe", ".msi"):
            for a in assets:
                n = a.get("name", "").lower()
                if n.endswith(suffix) and "win" in n:
                    return a
        for a in assets:
            if a.get("name", "").lower().endswith(".exe"):
                return a
    return None


def is_appimage_file(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(16)
        return head[:4] == b"\x7fELF" and head[8:10] == b"AI"
    except OSError:
        return False


def update_appimage(info: UpdateInfo, progress=None, current: str | None = None) -> Path:
    """Download, verify and swap the AppImage in place. Returns the new path."""
    current_path = Path(current or os.environ["APPIMAGE"])
    asset = pick_asset(info.assets, "appimage")
    if not asset:
        raise RuntimeError("This release has no AppImage for your system.")
    fd, tmp = tempfile.mkstemp(prefix=".swale-update-", suffix=".AppImage", dir=str(current_path.parent))
    os.close(fd)
    tmp_path = Path(tmp)
    try:
        _download(asset["browser_download_url"], tmp_path, progress)
        size = asset.get("size")
        if size and tmp_path.stat().st_size != size:
            raise RuntimeError("Download was incomplete - please try again.")
        if not is_appimage_file(tmp_path):
            raise RuntimeError("The downloaded file isn't a valid AppImage.")
        want = _expected_sha(info.assets, asset["name"])
        if not want:
            raise RuntimeError("The release has no checksum for this download, so Swale didn't install it. "
                               "Download it by hand from the release page instead.")
        if _sha256(tmp_path) != want:
            raise RuntimeError("Checksum mismatch - the update was not installed.")
        tmp_path.chmod(tmp_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        os.replace(tmp_path, current_path)
        return current_path
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def restart_appimage(path: str | None = None) -> None:
    target = path or os.environ["APPIMAGE"]
    env = {k: v for k, v in os.environ.items() if k != "SWALE_CHILD"}
    subprocess.Popen([target, "--restarted"], start_new_session=True, env=env)


def update_windows(info: UpdateInfo, progress=None) -> Path:  # pragma: no cover - Windows only
    asset = pick_asset(info.assets, "windows")
    if not asset:
        raise RuntimeError("This release has no Windows download.")
    dest = Path(tempfile.mkdtemp(prefix="swale-update-")) / Path(asset["name"]).name
    _download(asset["browser_download_url"], dest, progress)
    size = asset.get("size")
    if size and dest.stat().st_size != size:
        dest.unlink(missing_ok=True)
        raise RuntimeError("Download was incomplete - please try again.")
    want = _expected_sha(info.assets, asset["name"])
    if not want or _sha256(dest) != want:
        dest.unlink(missing_ok=True)
        raise RuntimeError("Checksum mismatch - the update was not installed." if want else
                           "The release has no checksum for this download, so Swale didn't install it. "
                           "Download it by hand from the release page instead.")
    if dest.suffix.lower() == ".zip":
        os.startfile(str(dest.parent))  # type: ignore[attr-defined]
    else:
        subprocess.Popen([str(dest)], **popen_flags())
    return dest


def source_hint() -> str:
    root = Path(swale.__file__).resolve().parents[1]
    if (root / ".git").exists():
        return f"cd {shlex.quote(str(root))} && git pull && ./install.sh"
    return "Download the new release and run ./install.sh again."
