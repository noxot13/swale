"""Create a Desktop shortcut for Swale (Linux .desktop, Windows .lnk)."""
from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from swale import APP_ID, APP_NAME
from swale.paths import assets_dir, data_dir, desktop_dir
from swale.platform.base import popen_flags


def launcher_command() -> list[str]:
    """Best command to start this Swale install."""
    appimage = os.environ.get("APPIMAGE")
    if appimage and Path(appimage).exists():
        return [appimage]
    exe = windows_launcher()
    if exe:
        return [str(exe)]
    if getattr(sys, "frozen", False):
        return [sys.executable]
    found = shutil.which(APP_ID)
    if found:
        return [found]
    local = Path.home() / ".local" / "bin" / APP_ID
    if local.exists():
        return [str(local)]
    return [sys.executable, "-m", APP_ID]


def windows_launcher() -> Path | None:
    """Swale.exe of the Windows package (it sets SWALE_EXE; else look next to python/)."""
    if sys.platform != "win32":
        return None
    env = os.environ.get("SWALE_EXE")
    if env and Path(env).exists():
        return Path(env)
    guess = Path(sys.executable).resolve().parent.parent / "Swale.exe"
    return guess if guess.exists() else None


def windows_icon(target: str) -> str:
    """Icon for the .lnk: swale.ico beside Swale.exe, the bundled asset, or the exe's own icon."""
    for ico in (Path(target).parent / "swale.ico", assets_dir() / "swale.ico"):
        if ico.exists():
            return str(ico)
    return target


def windows_shortcut_script(path: Path, cmd: list[str], icon: str) -> str:
    """PowerShell that writes a real .lnk via the WScript.Shell COM object."""
    target, args = cmd[0], " ".join(f'"{a}"' for a in cmd[1:])
    return (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut(" + _ps_quote(str(path)) + ");"
        "$s.TargetPath = " + _ps_quote(target) + ";"
        "$s.Arguments = " + _ps_quote(args) + ";"
        "$s.WorkingDirectory = " + _ps_quote(str(Path(target).parent)) + ";"
        "$s.IconLocation = " + _ps_quote(icon + ",0") + ";"
        "$s.Description = " + _ps_quote(f"{APP_NAME} media toolkit") + ";"
        "$s.Save()"
    )


def icon_ref() -> str:
    """Theme icon name if installed, else an absolute path to the bundled icon."""
    for base in (Path.home() / ".local/share/icons/hicolor", Path("/usr/share/icons/hicolor")):
        if (base / "scalable/apps/swale.svg").exists() or (base / "256x256/apps/swale.png").exists():
            return APP_ID
    png = assets_dir() / "swale.png"
    if os.environ.get("APPIMAGE") and png.exists():
        # The AppImage's files vanish when it exits: keep a copy of the icon that stays.
        keep = data_dir() / "icons" / "swale.png"
        try:
            keep.parent.mkdir(parents=True, exist_ok=True)
            if not keep.exists() or keep.read_bytes() != png.read_bytes():
                shutil.copyfile(png, keep)
            return str(keep)
        except OSError:
            pass
    return str(png if png.exists() else assets_dir() / "swale.svg")


def desktop_entry(cmd: list[str], icon: str) -> str:
    exec_line = " ".join(shlex.quote(c) for c in cmd)
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        "GenericName=Media Toolkit\n"
        "Comment=Download, record and convert audio & video\n"
        f"Exec={exec_line}\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=AudioVideo;Audio;Video;\n"
        f"StartupWMClass={APP_ID}\n"
    )


def shortcut_path(desktop: Path | None = None) -> Path:
    desktop = desktop or desktop_dir()
    return desktop / (f"{APP_NAME}.lnk" if sys.platform == "win32" else f"{APP_ID}.desktop")


def public_shortcut_path() -> Path | None:
    """Windows: the all-users Desktop shortcut the installer makes for an "all users" install."""
    if sys.platform != "win32":
        return None
    import os
    pub = os.environ.get("PUBLIC")
    return Path(pub) / "Desktop" / f"{APP_NAME}.lnk" if pub else None


def shortcut_exists(desktop: Path | None = None) -> bool:
    if shortcut_path(desktop).exists():
        return True
    pub = public_shortcut_path() if desktop is None else None
    return bool(pub and pub.exists())


def create_desktop_shortcut(desktop: Path | None = None) -> Path:
    """Create (or refresh) the shortcut. Returns its path; raises OSError on failure."""
    desktop = desktop or desktop_dir()
    desktop.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        return _create_windows(desktop)
    path = shortcut_path(desktop)
    path.write_text(desktop_entry(launcher_command(), icon_ref()), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    # GNOME/Nautilus also wants the file marked trusted; KDE only needs +x.
    if shutil.which("gio"):
        try:
            subprocess.run(["gio", "set", str(path), "metadata::trusted", "true"],
                           capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass
    return path


def remove_desktop_shortcut(desktop: Path | None = None) -> bool:
    """Delete Swale's desktop shortcut. Returns True if one was removed."""
    path = shortcut_path(desktop)
    if path.exists() or path.is_symlink():
        path.unlink()
        return True
    return False


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _create_windows(desktop: Path) -> Path:
    path = shortcut_path(desktop)
    cmd = launcher_command()
    script = windows_shortcut_script(path, cmd, windows_icon(cmd[0]))
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script],
                       capture_output=True, text=True, timeout=30, **popen_flags())
    if r.returncode != 0 or not path.exists():
        raise OSError(r.stderr.strip() or "PowerShell could not create the shortcut.")
    stamp_aumid(path)
    return path


def stamp_aumid(lnk: Path) -> bool:
    """Windows installer build: give the shortcut Swale's AppUserModelID (Swale.exe --set-aumid), so
    the taskbar shows the running window under this icon. Harmless when it can't."""
    exe = os.environ.get("SWALE_EXE", "")
    if sys.platform != "win32" or not exe or not Path(exe).exists():
        return False
    try:
        r = subprocess.run([exe, "--set-aumid", str(lnk)], capture_output=True, timeout=20, **popen_flags())
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# ---- AppImage: app-launcher entry ---------------------------------------------------------
APPIMAGE_ENTRY = "swale-appimage.desktop"
APPIMAGE_NAME = f"{APP_NAME} (AppImage)"


def applications_dir() -> Path:
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "applications"


def appimage_entry_path() -> Path:
    return applications_dir() / APPIMAGE_ENTRY


def appimage_entry(appimage: str, icon: str) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APPIMAGE_NAME}\n"
        "GenericName=Media Toolkit\n"
        "Comment=Download, record and convert audio & video\n"
        f"Exec={shlex.quote(appimage)} %U\n"
        f"TryExec={appimage}\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=AudioVideo;Audio;Video;\n"
        f"StartupWMClass={APP_ID}\n"
        "X-Swale-AppImage=true\n"
    )


def register_appimage_launcher(appimage: str | None = None) -> Path | None:
    """Add (or refresh) the 'Swale (AppImage)' entry in the app launcher. If the AppImage was
    moved or renamed, the entry is rewritten with the new path. Returns the entry path when it
    was written, None when nothing changed or this isn't an AppImage."""
    appimage = appimage or os.environ.get("APPIMAGE")
    if sys.platform == "win32" or not appimage or not Path(appimage).exists():
        return None
    path = appimage_entry_path()
    text = appimage_entry(str(Path(appimage).resolve()), icon_ref())
    try:
        if path.exists() and path.read_text(encoding="utf-8") == text:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    except OSError:
        return None
    if shutil.which("update-desktop-database"):
        try:
            from swale.platform.base import popen_flags
            subprocess.run(["update-desktop-database", str(path.parent)], capture_output=True, timeout=10,
                           **popen_flags())
        except (OSError, subprocess.SubprocessError):
            pass
    return path


def unregister_appimage_launcher() -> bool:
    path = appimage_entry_path()
    if path.exists():
        path.unlink()
        return True
    return False


def appimage_launcher_registered() -> bool:
    return appimage_entry_path().exists()
