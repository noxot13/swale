"""Platform interface. Each OS backend implements these few hooks."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# Swale records and converts at the same quality everywhere: 48 kHz stereo.
SAMPLE_RATE = 48000
CHANNELS = 2
BYTES_PER_FRAME = 4  # s16le * 2 channels


@dataclass
class AudioSource:
    id: str            # what the capture tool needs (e.g. a PulseAudio source name)
    label: str         # human friendly name
    is_default: bool = False


@dataclass
class TrackInfo:
    title: str = ""
    artist: str = ""
    player: str = ""
    playing: bool = False
    album: str = ""
    art_url: str = ""   # mpris:artUrl (file://, http:// or https://)

    @property
    def display(self) -> str:
        if self.artist and self.title:
            return f"{self.artist} - {self.title}"
        return self.title or ""

    def key(self) -> str:
        return f"{self.artist}\x00{self.title}"


def popen_flags() -> dict:
    """Hide console windows for child processes on Windows."""
    if sys.platform == "win32":
        return {"creationflags": CREATE_NO_WINDOW}
    return {}


CREATE_NO_WINDOW = 0x08000000


def kill_tree(proc: subprocess.Popen, force: bool = False) -> None:
    """Stop a child process *and* everything it started (yt-dlp -> ffmpeg, ...).

    POSIX: the child runs in its own session, so signal its whole process group.
    Windows: taskkill /T walks the process tree (yt-dlp.exe is a launcher process
    that starts a second copy of itself, so terminate() alone would leave it running).
    ``force``: SIGKILL instead of SIGTERM on POSIX (Windows always forces).
    """
    if proc is None or proc.poll() is not None:
        return
    try:
        if sys.platform != "win32":
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL if force else signal.SIGTERM)
            return
        r = subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           timeout=10, **popen_flags())
        if r.returncode != 0 and proc.poll() is None:
            proc.terminate()
    except (OSError, ProcessLookupError, subprocess.SubprocessError):
        try:
            proc.terminate()
        except OSError:
            pass


def bundled_bin_dir() -> Path | None:
    """The Windows package's own tools folder (ffmpeg.exe, ffprobe.exe, yt-dlp.exe, deno.exe).

    Layout: <Swale>/python/pythonw.exe + <Swale>/bin/. The Swale.exe launcher also
    passes it in SWALE_BIN. Returns None when Swale isn't running from such a package.
    """
    env = os.environ.get("SWALE_BIN")
    if env and Path(env).is_dir():
        return Path(env)
    if sys.platform == "win32":
        d = Path(sys.executable).resolve().parent.parent / "bin"
        if (d / "ffmpeg.exe").exists():
            return d
    return None


MANAGED_TOOLS = ("ffmpeg", "ffprobe", "ffplay", "deno", "playerctl")


def managed_tools_dir() -> Path | None:
    """Swale's own updated tools (Settings > Updates): ~/.local/share/swale/bin or
    %LOCALAPPDATA%\\swale\\bin - only when it holds ffmpeg / deno / playerctl copies."""
    from swale.paths import managed_bin_dir
    d = managed_bin_dir()
    ext = ".exe" if sys.platform == "win32" else ""
    return d if any((d / f"{t}{ext}").exists() for t in MANAGED_TOOLS) else None


def _same_dir(a: str, b: str | Path) -> bool:
    return bool(a) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(str(b)))


def setup_tool_path() -> Path | None:
    """Put Swale's tool folders first on PATH, so Swale and the tools it starts (yt-dlp needs
    ffmpeg + deno) find them: updated copies (managed bin) first, then the Windows package's
    bundled bin/. Returns the first folder added (None when there is nothing to add)."""
    first = None
    for d in [x for x in (bundled_bin_dir(), managed_tools_dir()) if x is not None]:   # reversed priority
        parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p and not _same_dir(p, d)]
        os.environ["PATH"] = os.pathsep.join([str(d), *parts])
        first = d
    return first


def system_which(name: str) -> str | None:
    """shutil.which, ignoring Swale's own managed bin folder (= the "system" copy)."""
    from swale.paths import managed_bin_dir
    md = managed_bin_dir()
    path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if p and not _same_dir(p, md))
    return shutil.which(name, path=path)


def console_python() -> str:
    """python.exe instead of pythonw.exe for child processes whose output we read (pip,
    the WASAPI capture helper). They run hidden thanks to CREATE_NO_WINDOW."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return sys.executable


def run_quiet(cmd: list[str], timeout: float = 5.0, env: dict | None = None) -> subprocess.CompletedProcess | None:
    try:
        full_env = dict(os.environ, **env) if env else None
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=full_env, **popen_flags())
    except (OSError, subprocess.SubprocessError):
        return None


class PlatformBackend:
    name = "generic"

    # ---- audio capture -------------------------------------------------
    def audio_system(self) -> str:
        """Short description, e.g. 'PipeWire (pulse)'."""
        return "unknown"

    def capture_backends(self) -> list[str]:
        """Names of capture methods that are usable on this machine."""
        return []

    def list_monitor_sources(self) -> list[AudioSource]:
        return []

    def capture_command(self, source: AudioSource | str, backend: str | None = None) -> list[str]:
        """Command that writes raw s16le / 48 kHz / stereo PCM to stdout."""
        raise NotImplementedError("System audio capture is not available on this platform yet.")

    # ---- now playing ----------------------------------------------------
    def now_playing_methods(self) -> list[str]:
        return []

    def now_playing(self) -> TrackInfo | None:
        return None

    # ---- misc -----------------------------------------------------------
    def open_path(self, path: str) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    @staticmethod
    def which(name: str) -> str | None:
        return shutil.which(name)
