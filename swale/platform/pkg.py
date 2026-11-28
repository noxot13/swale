"""Distro-aware 'how do I install X' hints (Arch, Debian/Ubuntu, Fedora, openSUSE)."""
from __future__ import annotations

import shutil
import sys

# Package names that differ between package managers.
_NAMES = {
    "python-pip": {"apt": "python3-pip", "dnf": "python3-pip", "zypper": "python3-pip"},
}
_CMDS = (("pacman", "sudo pacman -S"), ("apt", "sudo apt install"), ("dnf", "sudo dnf install"),
         ("zypper", "sudo zypper install"))


def package_manager() -> str | None:
    if sys.platform == "win32":
        return None
    for pm, _ in _CMDS:
        if shutil.which(pm):
            return pm
    return None


def install_command(pkg: str, pm: str | None = "auto", upgrade: bool = False) -> str | None:
    """e.g. 'sudo apt install ffmpeg', or None when no known package manager is found."""
    if pm == "auto":
        pm = package_manager()
    if not pm:
        return None
    name = _NAMES.get(pkg, {}).get(pm, pkg)
    if pm == "pacman" and upgrade:
        return f"sudo pacman -Syu {name}"
    if upgrade and pm == "apt":
        return f"sudo apt install --only-upgrade {name}"
    return f"{dict(_CMDS)[pm]} {name}"


WINDOWS_BUNDLED = {"ffmpeg", "ffprobe", "ffplay", "yt-dlp", "deno"}


def install_hint(pkg: str, pm: str | None = "auto", platform: str | None = None) -> str:
    """Short text for messages: 'sudo apt install ffmpeg' or 'your package manager'."""
    if (platform or sys.platform) == "win32":
        if pkg in WINDOWS_BUNDLED:
            return (f"the Windows version of Swale ships {pkg}.exe in its bin folder - "
                    "reinstall Swale if it went missing")
        if pkg == "python-pip":
            return "reinstall Swale - its bundled Python includes pip"
        return f"install {pkg} and add it to PATH"
    return install_command(pkg, pm) or f"your package manager ({pkg})"
