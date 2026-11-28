"""Windows backend: WASAPI loopback capture + Windows Media Session (SMTC) now-playing.

* Capture: ``swale.platform.wasapi_capture`` runs as a hidden child process (bundled
  python.exe + the ``soundcard`` package) and writes s16le / 48 kHz / stereo PCM to
  stdout - exactly what the Linux capture tools produce, so the recorder's track and
  silence splitting is shared.
* Now playing: GlobalSystemMediaTransportControlsSessionManager through the
  ``winrt-Windows.Media.Control`` wheels. Cover thumbnails are cached as files and
  handed to the recorder as file:// URLs, like MPRIS artUrl on Linux.
Both are optional: without the packages Swale still runs (recording / names unavailable).
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import os
import sys
import threading
from pathlib import Path

from swale.platform.base import (CHANNELS, SAMPLE_RATE, AudioSource, PlatformBackend, TrackInfo,
                                 console_python, setup_tool_path)

DEFAULT_ID = "wasapi:default"
DEFAULT_LABEL = "Default output (follows your speakers/headphones)"
APP_USER_MODEL_ID = "Swale.MediaToolkit"


def _has(module: str) -> bool:
    if module in sys.modules:                 # already imported (None = known missing)
        return sys.modules[module] is not None
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def prepare_process() -> None:
    """Call once at start-up on Windows: bundled tools on PATH, own taskbar identity,
    and a log file when started without a console (pythonw.exe)."""
    setup_tool_path()
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        pass
    if sys.stderr is None or sys.stdout is None:
        try:
            from swale.paths import data_dir
            log = data_dir() / "swale.log"
            if log.exists() and log.stat().st_size > 1_000_000:
                log.unlink()
            fh = open(log, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - lives for the process
            if sys.stderr is None:
                sys.stderr = fh
            if sys.stdout is None:
                sys.stdout = fh
        except OSError:
            pass


class WindowsBackend(PlatformBackend):
    name = "windows"

    def __init__(self) -> None:
        self._smtc_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._manager = None
        self._art_key = ""
        self._art_url = ""

    # ---- audio capture -------------------------------------------------
    def audio_system(self) -> str:
        return "Windows audio (WASAPI)"

    def capture_backends(self) -> list[str]:
        return ["wasapi"] if _has("soundcard") else []

    def list_monitor_sources(self) -> list[AudioSource]:
        sources = [AudioSource(DEFAULT_ID, DEFAULT_LABEL, True)]
        try:
            import soundcard as sc  # noqa: PLC0415 - optional, Windows only
            default = sc.default_speaker()
            for sp in sc.all_speakers():
                sources.append(AudioSource(f"wasapi:{sp.id}", sp.name,
                                           bool(default and sp.id == default.id)))
        except Exception:  # noqa: BLE001 - no audio devices / package missing
            pass
        return sources

    def capture_command(self, source, backend=None) -> list[str]:
        if not self.capture_backends():
            raise RuntimeError("Recording needs the 'soundcard' package, which ships with the Windows "
                               "version of Swale - reinstall Swale.")
        sid = source.id if isinstance(source, AudioSource) else str(source or DEFAULT_ID)
        if sid in ("", "@DEFAULT_MONITOR@"):
            sid = DEFAULT_ID
        flags = ["-I"] if sys.flags.isolated else []
        return [console_python(), *flags, "-m", "swale.platform.wasapi_capture",
                "--device", sid.removeprefix("wasapi:"), "--rate", str(SAMPLE_RATE),
                "--channels", str(CHANNELS)]

    # ---- now playing (Windows Media Session) ------------------------------
    def now_playing_methods(self) -> list[str]:
        return ["Windows Media Session"] if _has("winrt.windows.media.control") else []

    def now_playing(self) -> TrackInfo | None:
        if not self.now_playing_methods():
            return None
        with self._smtc_lock:
            try:
                if self._loop is None or self._loop.is_closed():
                    self._loop = asyncio.new_event_loop()
                return self._loop.run_until_complete(asyncio.wait_for(self._smtc(), 4))
            except Exception:  # noqa: BLE001 - never break the recorder over metadata
                self._manager = None
                return None

    async def _smtc(self) -> TrackInfo | None:
        from winrt.windows.media.control import (  # noqa: PLC0415
            GlobalSystemMediaTransportControlsSessionManager as Manager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status)
        if self._manager is None:
            self._manager = await Manager.request_async()
        session = self._manager.get_current_session()
        if session is None:
            return None
        props = await session.try_get_media_properties_async()
        if props is None:
            return None
        playback = session.get_playback_info()
        playing = bool(playback and playback.playback_status == Status.PLAYING)
        info = TrackInfo(title=props.title or "", artist=props.artist or props.album_artist or "",
                         album=props.album_title or "", player=session.source_app_user_model_id or "",
                         playing=playing)
        key = info.key() + "\x00" + info.album
        if info.title and key != self._art_key:
            self._art_key = key
            self._art_url = (await self._save_thumbnail(props.thumbnail, key)
                             if props.thumbnail is not None else "")
        elif not info.title:
            self._art_key, self._art_url = "", ""
        info.art_url = self._art_url
        return info

    @staticmethod
    async def _save_thumbnail(ref, key: str) -> str:
        """Copy the session thumbnail to a cache file; return its file:// URL ('' on failure)."""
        try:
            from winrt.windows.storage.streams import Buffer, InputStreamOptions  # noqa: PLC0415
            stream = await ref.open_read_async()
            size = int(stream.size)
            if size <= 0 or size > 8 * 1024 * 1024:
                return ""
            buf = Buffer(size)
            await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
            data = bytes(memoryview(buf)[: buf.length])
            return save_art_bytes(data, key)
        except Exception:  # noqa: BLE001
            return ""

    # ---- misc -----------------------------------------------------------
    def open_path(self, path: str) -> None:
        os.startfile(path)  # type: ignore[attr-defined]


def art_cache_dir() -> Path:
    from swale.paths import data_dir
    d = data_dir() / "cache" / "media-session"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_art_bytes(data: bytes, key: str, folder: Path | None = None) -> str:
    """Write cover bytes to <cache>/<hash>.<ext> (keeps the last 50) and return a file:// URL."""
    if not data:
        return ""
    ext = ".png" if data[:8] == b"\x89PNG\r\n\x1a\n" else ".jpg"
    folder = folder or art_cache_dir()
    path = folder / (hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:16] + ext)
    path.write_bytes(data)
    old = sorted(folder.glob("*.*"), key=lambda p: p.stat().st_mtime)[:-50]
    for p in old:
        try:
            p.unlink()
        except OSError:
            pass
    return path.resolve().as_uri()
