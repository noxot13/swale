"""System-audio recorder with three split modes.

Raw PCM (s16le, 48 kHz, stereo) comes from the platform capture command.
We measure the level of every chunk and stream audio into one ffmpeg encoder
per track (which resamples to the chosen rate / channels). Split modes:
  * "title"   (default) - new file only when the player's song title changes
                (MPRIS). Never splits on quiet passages. Without a player
                title it records one continuous file.
  * "silence" - new file when audio returns after >= silence_sec below silence_db.
  * "none"    - one continuous file.
Files are named "Artist - Title" when metadata is known, otherwise by time,
and finished files get artist / title / album + cover art embedded.
"""
from __future__ import annotations

import array
import collections
import math
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from swale.core.audio import CHANNELS, DEFAULT_FORMAT, SAMPLE_RATE, ffmpeg_audio_args, format_ext
from swale.core.tagger import fetch_art, tag_file
from swale.platform import get_platform
from swale.platform.base import BYTES_PER_FRAME, TrackInfo, kill_tree, popen_flags

CHUNK_SEC = 0.05
CHUNK_BYTES = int(SAMPLE_RATE * CHUNK_SEC) * BYTES_PER_FRAME
NAME_GRACE_SEC = 6.0   # metadata changes in the first seconds rename instead of split


def level_db(chunk: bytes) -> float:
    if len(chunk) < 4:
        return -120.0
    a = array.array("h")
    a.frombytes(chunk[: len(chunk) - (len(chunk) % 2)])
    if not a:
        return -120.0
    # RMS over a decimated view keeps this cheap.
    step = 4
    sq = sum(x * x for x in a[::step]) / max(1, len(a[::step]))
    rms = math.sqrt(sq) / 32768.0
    return 20 * math.log10(rms) if rms > 1e-6 else -120.0


def safe_name(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", s).strip(" .")
    return s[:150] or "Recording"


SPLIT_MODES = ("title", "silence", "none")


@dataclass
class RecorderConfig:
    source: str = "@DEFAULT_MONITOR@"
    backend: str | None = None
    fmt: str = DEFAULT_FORMAT
    out_dir: str = str(Path.home() / "Music" / "Swale" / "Recordings")
    split_mode: str = "title"
    silence_db: float = -50.0
    silence_sec: float = 1.5
    mpris_names: bool = True     # read player info (names, tags, title splits)
    min_track_sec: float = 5.0
    rate: int = SAMPLE_RATE
    channels: int = CHANNELS
    tag: bool = True             # embed artist/title/album + cover art

    @property
    def split(self) -> bool:     # backwards compatibility
        return self.split_mode != "none"


class _Track:
    def __init__(self, cfg: RecorderConfig, info: TrackInfo | None, index: int):
        self.cfg = cfg
        self.started = time.monotonic()
        self.index = index
        self.info = info
        self.ext = format_ext(cfg.fmt)
        args = ffmpeg_audio_args(cfg.fmt, cfg.rate, cfg.channels)
        Path(cfg.out_dir).mkdir(parents=True, exist_ok=True)
        self.tmp = Path(cfg.out_dir) / f".swale-rec-{os.getpid()}-{index}.{self.ext}"
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "s16le", "-ar", str(SAMPLE_RATE),
               "-ac", str(CHANNELS), "-i", "-", *args, str(self.tmp)]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, **popen_flags())
        self.frames = 0
        self.stamp = datetime.now()
        # Cover art is fetched as soon as the player announces it: browsers often delete or
        # overwrite their temporary thumbnail file when the next video starts.
        self.art_bytes: bytes | None = None
        self.art_src = ""
        self._art_lock = threading.Lock()
        self._art_threads: list[threading.Thread] = []
        if info and info.art_url:
            self.request_art(info.art_url)

    def request_art(self, url: str) -> None:
        """Fetch & cache the cover art for this track in the background (once per URL)."""
        if not url or url == self.art_src:
            return
        self.art_src = url

        def work(u=url):
            data = fetch_art(u)
            with self._art_lock:
                if data and self.art_src == u:
                    self.art_bytes = data
                elif data and self.art_bytes is None:
                    self.art_bytes = data
        t = threading.Thread(target=work, daemon=True)
        self._art_threads.append(t)
        t.start()

    def update_meta(self, meta: TrackInfo) -> bool:
        """Same track, newer details (late/changed artUrl, album). Returns True if art was requested."""
        if self.info is None:
            return False
        if meta.album and meta.album != self.info.album:
            self.info.album = meta.album
        if meta.art_url and meta.art_url != self.info.art_url:
            self.info.art_url = meta.art_url
            self.request_art(meta.art_url)
            return True
        return False

    def cover_art(self, wait: float = 6.0) -> bytes | None:
        """Cached bytes if we already have them; else wait briefly for a running fetch,
        and only then fall back to reading the URL now."""
        deadline = time.monotonic() + wait
        for t in list(self._art_threads):
            t.join(max(0.0, deadline - time.monotonic()))
        with self._art_lock:
            if self.art_bytes:
                return self.art_bytes
        return fetch_art(self.info.art_url) if self.info and self.info.art_url else None

    @property
    def seconds(self) -> float:
        return self.frames / SAMPLE_RATE

    def write(self, chunk: bytes) -> None:
        try:
            self.proc.stdin.write(chunk)  # type: ignore[union-attr]
            self.frames += len(chunk) // BYTES_PER_FRAME
        except (BrokenPipeError, OSError):
            pass

    def display(self) -> str:
        if self.info and self.info.display:
            return self.info.display
        return f"Recording {self.stamp:%Y-%m-%d %H-%M-%S}"

    def finish(self, keep: bool) -> Path | None:
        try:
            self.proc.stdin.close()  # type: ignore[union-attr]
        except OSError:
            pass
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        if not keep or not self.tmp.exists():
            self.tmp.unlink(missing_ok=True)
            return None
        base = safe_name(self.display())
        if not (self.info and self.info.display):
            base = f"{self.index:02d} {base}"
        dest = self.tmp.with_name(f"{base}.{self.ext}")
        n = 2
        while dest.exists():
            dest = self.tmp.with_name(f"{base} ({n}).{self.ext}")
            n += 1
        self.tmp.replace(dest)
        if self.cfg.tag and self.info and (self.info.title or self.info.artist):
            art = self.cover_art()
            tag_file(dest, self.info.title, self.info.artist, self.info.album, art)
        return dest


class Recorder(QObject):
    level = Signal(float)              # dBFS of the latest chunk
    status = Signal(str)               # "Listening", "Recording", "Silence", "Stopped"
    track_changed = Signal(str)        # current track display name
    track_saved = Signal(str)          # path of a finished file
    elapsed = Signal(float)            # seconds since start
    hint = Signal(str)                 # muted, non-error notes for the UI
    error = Signal(str)
    running_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread: threading.Thread | None = None
        self._meta_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._now: TrackInfo | None = None
        self._now_lock = threading.Lock()
        self.saved: list[str] = []

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    poll_interval = 1.0

    def start(self, cfg: RecorderConfig, cmd_override: list[str] | None = None,
              meta_provider=None) -> None:
        """cmd_override: any command producing s16le/48k/stereo on stdout.
        meta_provider: callable returning TrackInfo | None (defaults to the OS now-playing).
        Both exist so the logic can be tested without real audio or players."""
        if self.running:
            if self._stop.is_set():   # the last recording is still being finished / saved
                self.hint.emit("Still saving the last recording - press Record again in a moment.")
            return
        plat = get_platform()
        try:
            cmd = cmd_override or plat.capture_command(cfg.source, cfg.backend)
        except (NotImplementedError, RuntimeError) as e:
            self.error.emit(str(e))
            return
        # a fresh stop flag per recording: a now-playing poller left over from the last one
        # keeps its own (set) flag and ends, instead of being revived by clear()
        self._stop = stop = threading.Event()
        self.saved = []
        self._now = None
        self._meta_provider = meta_provider or plat.now_playing
        if cfg.mpris_names and (meta_provider or plat.now_playing_methods()):
            self._meta_thread = threading.Thread(target=self._poll_meta, args=(stop,), daemon=True)
            self._meta_thread.start()
        self._thread = threading.Thread(target=self._run, args=(cfg, cmd, stop), daemon=True)
        self._thread.start()
        self.running_changed.emit(True)

    def stop(self) -> None:
        self._stop.set()
        self._kill()

    def _kill(self) -> None:
        kill_tree(self._proc)

    def wait(self, timeout: float = 10) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _poll_meta(self, stop: threading.Event | None = None) -> None:
        stop = stop or self._stop
        while not stop.is_set():
            try:
                info = self._meta_provider()
            except Exception:  # noqa: BLE001
                info = None
            with self._now_lock:
                self._now = info if (info and info.title) else None
            stop.wait(self.poll_interval)

    def _current_meta(self) -> TrackInfo | None:
        with self._now_lock:
            return self._now

    def _run(self, cfg: RecorderConfig, cmd: list[str], stop: threading.Event | None = None) -> None:
        stop = stop or self._stop
        kw = popen_flags()
        if os.name == "posix":
            kw["start_new_session"] = True
        try:
            self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          env=dict(os.environ, SWALE_CHILD="1"), **kw)
        except OSError as e:
            self.error.emit(f"Couldn't start audio capture: {e}")
            self.running_changed.emit(False)
            return
        # read the capture program's messages as they come: a chatty one (pw-record / parec
        # warnings) used to fill the pipe and stall the recording
        err_tail: collections.deque[bytes] = collections.deque(maxlen=64)
        proc = self._proc

        def drain():
            try:
                for line in iter(proc.stderr.readline, b""):  # type: ignore[union-attr]
                    err_tail.append(line)
            except (OSError, ValueError):
                pass
        drainer = threading.Thread(target=drain, daemon=True)
        drainer.start()
        self.status.emit("Listening - waiting for sound")
        t0 = time.monotonic()
        track: _Track | None = None
        index = 0
        quiet_for = 0.0
        last_ui = 0.0
        last_meta_key = ""
        seen_title = False
        hinted = False
        buf = b""
        try:
            while not stop.is_set():
                data = self._proc.stdout.read(CHUNK_BYTES)  # type: ignore[union-attr]
                if not data:
                    break
                buf += data
                if len(buf) < CHUNK_BYTES:
                    continue
                chunk, buf = buf[:CHUNK_BYTES], buf[CHUNK_BYTES:]
                db = level_db(chunk)
                loud = db > cfg.silence_db
                meta = self._current_meta() if cfg.mpris_names else None
                mkey = meta.key() if meta else ""
                if mkey:
                    seen_title = True

                if track is not None and mkey and mkey == last_meta_key and meta is not None:
                    # Same track: the cover URL often arrives (or changes) a moment later.
                    if track.info is not None and track.info.key() == mkey:
                        track.update_meta(meta)
                if track is not None and mkey and mkey != last_meta_key:
                    # Title changed while recording -> rename (early) or split (title mode).
                    if time.monotonic() - track.started < NAME_GRACE_SEC or track.info is None:
                        track.info = replace(meta)
                        if meta.art_url:
                            track.request_art(meta.art_url)
                        self.track_changed.emit(track.display())
                    elif cfg.split_mode == "title":
                        self._close(track, cfg)
                        track = None
                        quiet_for = 0.0
                    else:
                        self.track_changed.emit(meta.display if meta else "")
                if mkey:
                    last_meta_key = mkey

                if loud:
                    quiet_for = 0.0
                    if track is None:
                        index += 1
                        track = _Track(cfg, replace(meta) if meta else None, index)
                        last_meta_key = mkey or last_meta_key
                        self.track_changed.emit(track.display())
                        self.status.emit("Recording")
                    track.write(chunk)
                else:
                    quiet_for += CHUNK_SEC
                    if track is not None:
                        track.write(chunk)
                        if cfg.split_mode == "silence" and quiet_for >= cfg.silence_sec:
                            self._close(track, cfg)
                            track = None
                            self.status.emit("Silence - waiting for the next track")

                if (cfg.split_mode == "title" and not seen_title and not hinted
                        and time.monotonic() - t0 > NAME_GRACE_SEC):
                    hinted = True
                    self.hint.emit("No player title detected - recording one continuous file. "
                                   "(Switch to 'Split on silence' to split by gaps instead.)")

                now = time.monotonic()
                if now - last_ui > 0.1:
                    last_ui = now
                    self.level.emit(db)
                    self.elapsed.emit(now - t0)
        except Exception as e:  # noqa: BLE001
            self.error.emit(f"Recording error: {e}")
        finally:
            if track is not None:
                self._close(track, cfg, final=True)
            self._kill()
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
            drainer.join(2)
            err = b"".join(err_tail)
            if err and not self.saved and not stop.is_set():
                self.error.emit(err.decode(errors="replace").strip()[-400:])
            stop.set()  # also ends the now-playing poller
            self.status.emit("Stopped")
            self.running_changed.emit(False)

    def _close(self, track: _Track, cfg: RecorderConfig, final: bool = False) -> None:
        keep = track.seconds >= (1.0 if final else cfg.min_track_sec)
        path = track.finish(keep)
        if path:
            self.saved.append(str(path))
            self.track_saved.emit(str(path))
