"""Per-user locations (XDG on Linux, Known Folders on Windows).

The OS user folders (Music / Videos / Desktop) are only looked up when Swale
needs a *default* (first run, or a setting that was never saved) - never polled.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from swale import APP_ID, APP_NAME


def _xdg(var: str, default: str) -> Path:
    v = os.environ.get(var)
    return Path(v) if v else Path.home() / default


def config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = _xdg("XDG_CONFIG_HOME", ".config")
    d = base / APP_ID
    d.mkdir(parents=True, exist_ok=True)
    return d


def data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = _xdg("XDG_DATA_HOME", ".local/share")
    d = base / APP_ID
    d.mkdir(parents=True, exist_ok=True)
    return d


def managed_bin_dir() -> Path:
    d = data_dir() / "bin"
    d.mkdir(parents=True, exist_ok=True)
    return d


def models_dir() -> Path:
    d = data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def addons_dir() -> Path:
    """Third-party add-on modules (drop-in .py files / packages)."""
    d = config_dir() / "addons"
    d.mkdir(parents=True, exist_ok=True)
    return d


def addon_runtime_dir(addon_id: str) -> Path:
    """Where an official add-on keeps its Python packages (pip --target)."""
    return data_dir() / "addons" / addon_id


def addon_code_dir() -> Path:
    """Updated official add-on code (newer than the copy shipped inside Swale)."""
    return data_dir() / "addon-code"


def backups_dir(component: str = "") -> Path:
    """Backups the updater keeps so a component can be rolled back."""
    d = data_dir() / "backups"
    return d / component if component else d


def overrides_dir() -> Path:
    """Your own versions of Swale's text files (notes, prompt snippets, the online config ...).
    A file here wins over the one Swale ships and survives every update. Always in your own data
    folder, never inside the AppImage / Program Files / pacman's files."""
    return data_dir() / "overrides"


def remote_dir() -> Path:
    """The last online config Swale downloaded (kept with its signature)."""
    return data_dir() / "remote"


def hotfix_dir() -> Path:
    """Signed hot-fixes: one or two replaced Python files for this exact Swale version."""
    return data_dir() / "hotfix"


def sites_dir() -> Path:
    """Updated site plug-ins (Suno, page grabber ...), newer than the ones Swale ships."""
    return data_dir() / "sites"


def work_tmp_dir(name: str = "") -> Path:
    """Scratch space inside Swale's own data folder (pip downloads, unpacking). Keeps big
    temporary files off a small /tmp (tmpfs) and on the same drive as the result."""
    d = data_dir() / "tmp" / name if name else data_dir() / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir(name: str = "") -> Path:
    d = data_dir() / "cache" / name if name else data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def firefox_profile_dir() -> Path:
    """Swale's own Firefox profile (Downloader > Sign in with Firefox)."""
    return data_dir() / "firefox-profile"


def assets_dir() -> Path:
    # Works from source, wheels and PyInstaller (sys._MEIPASS).
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "swale" / "assets"
    return Path(__file__).resolve().parent / "assets"


# ---- OS user folders ------------------------------------------------------
def parse_user_dirs(text: str, home: Path | None = None) -> dict[str, Path]:
    """Parse ~/.config/user-dirs.dirs (XDG_MUSIC_DIR="$HOME/Music" ...)."""
    home = home or Path.home()
    out: dict[str, Path] = {}
    for line in text.splitlines():
        m = re.match(r'\s*(XDG_[A-Z]+_DIR)\s*=\s*"?([^"]*)"?\s*$', line)
        if not m:
            continue
        val = m.group(2).replace("$HOME", str(home)).replace("${HOME}", str(home))
        if val.startswith("~"):
            val = str(home) + val[1:]
        if not os.path.isabs(val):
            val = str(home / val)
        p = Path(val)
        if p == home:  # XDG convention: equal to $HOME means "disabled"
            continue
        out[m.group(1)] = p
    return out


def _linux_user_dir(key: str) -> Path | None:
    f = _xdg("XDG_CONFIG_HOME", ".config") / "user-dirs.dirs"
    try:
        return parse_user_dirs(f.read_text(encoding="utf-8")).get(key)
    except OSError:
        return None


_WIN_FOLDERS = {  # Known Folder GUIDs
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
    "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
}


def _windows_known_folder(kind: str) -> Path | None:  # pragma: no cover - Windows only
    try:
        import ctypes
        from ctypes import wintypes
        from uuid import UUID

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                        ("Data4", ctypes.c_ubyte * 8)]

        u = UUID(_WIN_FOLDERS[kind])
        g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        ptr = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(ptr)) != 0:
            return None
        path = ptr.value
        ctypes.windll.ole32.CoTaskMemFree(ptr)
        return Path(path) if path else None
    except Exception:  # noqa: BLE001
        return None


def user_folder(kind: str) -> Path:
    """kind: 'music' | 'videos' | 'desktop' | 'pictures'."""
    fallback = {"music": "Music", "videos": "Videos", "desktop": "Desktop", "pictures": "Pictures"}[kind]
    p: Path | None = None
    if sys.platform == "win32":
        p = _windows_known_folder(kind)
        if not p:
            p = Path(os.environ.get("USERPROFILE", str(Path.home()))) / fallback
    elif sys.platform != "darwin":
        p = _linux_user_dir(f"XDG_{kind.upper()}_DIR")
    return p or (Path.home() / fallback)


def music_dir() -> Path:
    return user_folder("music")


def videos_dir() -> Path:
    return user_folder("videos")


def desktop_dir() -> Path:
    return user_folder("desktop")


def default_folders() -> dict[str, str]:
    """Swale-named default output folders (computed once, then saved)."""
    music, videos = music_dir(), videos_dir()
    return {
        "dl_audio_dir": str(music / APP_NAME),
        "dl_video_dir": str(videos / APP_NAME),
        "rec_dir": str(music / APP_NAME / "Recordings"),
        "conv_out_dir": str(music / APP_NAME / "Converted"),
        "tts_out_dir": str(music / APP_NAME / "TTS"),
    }
