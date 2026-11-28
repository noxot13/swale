"""Persistent download queue driving yt-dlp.

* Saved to ~/.config/swale/queue.json after every change (survives restarts).
* Playlists are expanded into one item per video (yt-dlp --flat-playlist -J).
* Finished videos are recorded by unique ID in a yt-dlp --download-archive, so
  resuming is safe even if the playlist was edited or reordered meanwhile.
  (Audio and video keep separate archives so you can grab both of one video.)
* .part files are kept (--continue) so an interrupted file resumes mid-way.
* A polite delay between playlist items avoids YouTube soft-blocks.
  "Auto (smart)" pacing: random 2-4 s for playlists under 25 items, 5-8 s for
  bigger ones, and an automatic slow-down (with a cool-down) after a 429.
"""
from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from swale.core import site_helpers
from swale.core.audio import CHANNELS, FORMATS, LOSSLESS, SAMPLE_RATE, ytdlp_audio_format
from swale.core.error_parser import FriendlyError, parse_error
from swale.paths import config_dir, firefox_profile_dir
from swale.platform.base import kill_tree, popen_flags

QUEUED, DOWNLOADING, CONVERTING, DONE, PAUSED, RATE_LIMITED, FAILED = (
    "Queued", "Downloading", "Converting", "Done", "Paused", "Rate-Limited", "Failed")
ACTIVE = (DOWNLOADING, CONVERTING)

VIDEO_HEIGHTS = {"best": None, "2160p": 2160, "1440p": 1440, "1080p": 1080, "720p": 720, "480p": 480,
                 "360p": 360}
VIDEO_CONTAINERS = ("original", "mp4", "mkv", "webm")
FPS_CAPS = ("", "60", "30", "24")
ORIGINAL = "orig"               # audio quality key: keep the source codec, no re-encode
LARGE_PLAYLIST = 25
AUTO_SMALL = (2.0, 4.0)
AUTO_LARGE = (5.0, 8.0)
MAX_BACKOFF = 4.0
AUTO_RATE_LIMIT_RETRIES = 2
COOLDOWN_SEC = 60.0


def auto_delay_range(playlist_size: int, backoff: float = 1.0) -> tuple[float, float]:
    lo, hi = AUTO_LARGE if playlist_size >= LARGE_PLAYLIST else AUTO_SMALL
    return lo * backoff, hi * backoff


def auto_delay(playlist_size: int, backoff: float = 1.0, rng: random.Random | None = None) -> float:
    lo, hi = auto_delay_range(playlist_size, backoff)
    return (rng or random).uniform(lo, hi)
PROGRESS_TAG = "SWALE|"


@dataclass
class QueueItem:
    url: str
    title: str = ""
    kind: str = "audio"             # audio | video
    quality: str = "320"            # audio format key (mp3_320, flac, orig, ...; "320" = old MP3 key)
                                    # or video key (best/1080p/...)
    container: str = "mp4"          # video only: original | mp4 | mkv | webm
    fps: str = ""                   # video only: "" (any) | 60 | 30 | 24 = frame-rate cap
    cookies: str = "none"
    subtitles: bool = False
    auto_subs: bool = True          # fall back to auto-generated captions
    out_dir: str = ""
    subdir: str = ""                # playlist folder name
    video_id: str = ""
    extractor: str = ""
    helper: str = ""                # site helper used instead of yt-dlp ("" | suno | page)
    from_playlist: bool = False
    playlist_size: int = 0
    status: str = QUEUED
    progress: float = 0.0
    detail: str = ""                # speed / eta / note
    filename: str = ""
    error: dict | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    added: float = field(default_factory=time.time)


def archive_path(kind: str) -> Path:
    return config_dir() / ("archive.txt" if kind == "audio" else "archive-video.txt")


def _safe_folder(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return name[:120]


def _load_archive(kind: str) -> set[str]:
    try:
        return {l.strip().lower() for l in archive_path(kind).read_text(encoding="utf-8").splitlines() if l.strip()}
    except OSError:
        return set()


def audio_format_key(quality: str) -> str:
    """Normalise an audio quality value: '320' (old) -> 'mp3_320'; 'orig' stays."""
    q = str(quality or "320")
    if q == ORIGINAL or q in FORMATS:
        return q
    return f"mp3_{q}" if q.isdigit() else "mp3_320"


def cookie_args(cookies: str) -> list[str]:
    if not cookies or cookies == "none":
        return []
    if cookies == "firefox-swale":          # Swale's own Firefox profile (Sign in with Firefox)
        return ["--cookies-from-browser", f"firefox:{firefox_profile_dir()}"]
    return ["--cookies-from-browser", cookies]


def video_selector(height: int | None, fps: str, prefer: str = "") -> str:
    """yt-dlp -f selector with optional height and frame-rate caps (falls back to any)."""
    flt = (f"[height<={height}]" if height else "") + (f"[fps<={fps}]" if fps else "")
    pv = f"[ext={prefer}]" if prefer else ""
    parts = []
    if prefer:
        parts += [f"bv*{flt}{pv}+ba[ext={'webm' if prefer == 'webm' else 'm4a'}]", f"bv*{flt}{pv}+ba"]
    parts += [f"bv*{flt}+ba", f"b{flt}"]
    if flt:
        parts += ["bv*+ba", "b"]
    out: list[str] = []
    for p in parts:
        if p not in out:
            out.append(p)
    return "/".join(out)


def build_command(ytdlp: str, item: QueueItem) -> list[str]:
    out = Path(item.out_dir).expanduser()
    if item.subdir:
        out = out / item.subdir
    cmd = [ytdlp, "--newline", "--continue", "--no-playlist", "--ignore-config",
           "--download-archive", str(archive_path(item.kind)),
           "--retries", "10", "--fragment-retries", "10", "--extractor-retries", "3",
           "--progress-template",
           "download:" + PROGRESS_TAG + "%(progress._percent_str)s|%(progress._speed_str)s|%(progress._eta_str)s",
           "-P", str(out), "-o", "%(title).200B.%(ext)s"]
    if item.kind == "audio":
        fmt = audio_format_key(item.quality)
        cmd += ["-f", "bestaudio/best", "-x"]
        if fmt == ORIGINAL:
            # keep the source codec (Opus / AAC ...) - no re-encode, no resample
            cmd += ["--audio-format", "best"]
        else:
            name, aq = ytdlp_audio_format(fmt)
            cmd += ["--audio-format", name] + (["--audio-quality", aq] if aq else [])
            cmd += ["--postprocessor-args", f"ExtractAudio:-ar {SAMPLE_RATE} -ac {CHANNELS}"]
        if fmt == ORIGINAL or FORMATS[fmt][1] != "wav":
            cmd += ["--embed-thumbnail", "--convert-thumbnails", "jpg"]
        cmd += ["--add-metadata"]
    else:
        h = VIDEO_HEIGHTS.get(item.quality)
        fps = item.fps if item.fps in FPS_CAPS else ""
        cont = item.container if item.container in VIDEO_CONTAINERS else "mp4"
        if cont == "mp4":
            cmd += ["-f", video_selector(h, fps), "--merge-output-format", "mp4/mkv",
                    "-S", "res,fps,vcodec:h264,acodec:aac"]
        elif cont == "webm":
            cmd += ["-f", video_selector(h, fps, "webm"), "--merge-output-format", "webm/mkv",
                    "-S", "res,fps,vcodec:vp9,acodec:opus"]
        elif cont == "mkv":
            cmd += ["-f", video_selector(h, fps), "--merge-output-format", "mkv", "--embed-thumbnail"]
        else:                                # original: whatever the site serves, merged as needed
            cmd += ["-f", video_selector(h, fps)]
        cmd += ["--add-metadata"]
    if item.subtitles:
        cmd += ["--write-subs", "--sub-langs", "en.*,-live_chat", "--convert-subs", "srt"]
        if item.auto_subs:
            cmd += ["--write-auto-subs"]
        if item.kind == "video":
            cmd += ["--embed-subs"]
    cmd += cookie_args(item.cookies)
    cmd += ["--", item.url]
    return cmd


class QueueManager(QObject):
    changed = Signal()                 # list structure changed
    item_updated = Signal(str)         # item id
    log = Signal(str)                  # raw log line
    friendly_error = Signal(object)    # FriendlyError
    running_changed = Signal(bool)
    message = Signal(str)              # short status-bar text

    def __init__(self, settings, ytdlp_resolver: Callable[[], str | None], parent=None):
        super().__init__(parent)
        self.settings = settings
        self._resolve = ytdlp_resolver
        self.path = config_dir() / "queue.json"
        self.items: list[QueueItem] = []
        self._lock = threading.RLock()
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._expanding = 0
        self.load()

    # ---- persistence ---------------------------------------------------
    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        known = set(QueueItem.__dataclass_fields__)
        for d in raw if isinstance(raw, list) else []:
            try:
                it = QueueItem(**{k: v for k, v in d.items() if k in known})
            except TypeError:
                continue
            if it.status in ACTIVE:
                it.status, it.detail = PAUSED, "Interrupted - press Resume"
            self.items.append(it)

    def save(self) -> None:
        with self._lock:
            data = [asdict(i) for i in self.items]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    # ---- queries -------------------------------------------------------
    def get(self, item_id: str) -> QueueItem | None:
        with self._lock:
            return next((i for i in self.items if i.id == item_id), None)

    @property
    def running(self) -> bool:
        return bool(self._worker and self._worker.is_alive())

    def counts(self) -> dict[str, int]:
        c: dict[str, int] = {}
        with self._lock:
            for i in self.items:
                c[i.status] = c.get(i.status, 0) + 1
        return c

    # ---- adding --------------------------------------------------------
    def add_urls(self, urls: list[str], opts: dict, autostart: bool = True) -> None:
        urls = [u.strip() for u in urls if u.strip() and not u.strip().startswith("#")]
        if not urls:
            return
        self._expanding += 1
        self.message.emit(f"Reading {len(urls)} link(s)...")
        threading.Thread(target=self._expand_all, args=(urls, dict(opts), autostart), daemon=True).start()

    def _expand_all(self, urls, opts, autostart):
        try:
            for u in urls:
                for it in self._expand(u, opts):
                    with self._lock:
                        self.items.append(it)
                self.save()
                self.changed.emit()
        finally:
            self._expanding -= 1
        self.message.emit("Links added to the queue.")
        if autostart:
            self.start()

    def _expand(self, url: str, opts: dict) -> list[QueueItem]:
        base = dict(kind=opts.get("kind", "audio"), quality=str(opts.get("quality", "320")),
                    container=opts.get("container", "mp4"), fps=str(opts.get("fps", "") or ""),
                    cookies=opts.get("cookies", "none"),
                    subtitles=bool(opts.get("subtitles")), auto_subs=bool(opts.get("auto_subs", True)),
                    out_dir=opts.get("out_dir", ""))
        helper = site_helpers.helper_for(url)
        if helper:                       # native site helper (e.g. Suno) - no yt-dlp needed
            title = url
            try:
                title = site_helpers.get_helper(helper).resolve(url).title
            except Exception:  # noqa: BLE001 - the real error shows when it downloads
                pass
            return [QueueItem(url=url, title=title, helper=helper, **base)]
        ytdlp = self._resolve()
        # A video opened from a YouTube "Mix" (list=RD...) means "just this video".
        if not ytdlp or re.search(r"[?&]list=(RD|UL)", url):
            return [QueueItem(url=url, title=url, **base)]
        cmd = [ytdlp, "--flat-playlist", "-J", "--ignore-config", "--no-warnings"]
        cmd += cookie_args(base["cookies"])
        cmd += ["--", url]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=180, **popen_flags())
            info = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None
        except (OSError, subprocess.SubprocessError, ValueError):
            info = None
        if not info:
            it = QueueItem(url=url, title=url, **base)
            if 'r' in locals() and r.stderr:
                self.log.emit(r.stderr.strip())
            return [it]
        archive = _load_archive(base["kind"])
        if info.get("_type") == "playlist" or info.get("entries") is not None:
            folder = _safe_folder(info.get("title") or "Playlist")
            out = []
            entries = [e for e in (info.get("entries") or []) if e]
            for e in entries:
                if not e:
                    continue
                vid, ie = e.get("id", ""), (e.get("ie_key") or info.get("extractor_key") or "")
                eurl = e.get("url") or e.get("webpage_url") or ""
                if not eurl.startswith("http"):
                    eurl = f"https://www.youtube.com/watch?v={vid}" if ie.lower().startswith("youtube") else eurl
                it = QueueItem(url=eurl, title=e.get("title") or vid or eurl, video_id=vid,
                               extractor=ie, from_playlist=True, subdir=folder,
                               playlist_size=len(entries), **base)
                if vid and f"{ie.lower()} {vid.lower()}" in archive:
                    it.status, it.progress, it.detail = DONE, 100.0, "Already downloaded"
                out.append(it)
            self.log.emit(f"Playlist '{info.get('title')}': {len(out)} item(s).")
            return out
        vid, ie = info.get("id", ""), info.get("extractor_key", "")
        it = QueueItem(url=info.get("webpage_url") or url, title=info.get("title") or url,
                       video_id=vid, extractor=ie, **base)
        if vid and f"{ie.lower()} {vid.lower()}" in archive:
            it.status, it.progress, it.detail = DONE, 100.0, "Already downloaded"
        return [it]

    # ---- controls ------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            for i in self.items:
                if i.status == PAUSED:
                    i.status, i.detail = QUEUED, ""
            if self.running and self._stop.is_set():
                self._worker.join(timeout=5)  # let a pausing worker finish
            if self.running:
                return
            self._stop.clear()
            self.backoff = 1.0
            self._auto_retries = 0
            self._announced: set[str] = set()
            self._worker = threading.Thread(target=self._run, daemon=True)
            self._worker.start()
        self.changed.emit()
        self.running_changed.emit(True)

    resume = start

    def pause(self) -> None:
        self._stop.set()
        self._kill_proc()
        with self._lock:
            for i in self.items:
                if i.status in ACTIVE + (QUEUED,):
                    i.status, i.detail = PAUSED, "Paused"
        self.save()
        self.changed.emit()
        self.message.emit("Paused. Partial files are kept - Resume continues where it stopped.")

    def retry_failed(self) -> None:
        with self._lock:
            for i in self.items:
                if i.status in (FAILED, RATE_LIMITED):
                    i.status, i.error, i.detail = QUEUED, None, ""
        self.save()
        self.changed.emit()
        self.start()

    def clear_done(self) -> None:
        with self._lock:
            self.items = [i for i in self.items if i.status != DONE]
        self.save()
        self.changed.emit()

    def remove(self, ids: list[str]) -> None:
        with self._lock:
            if self._current_id in ids:
                self._kill_proc()
            self.items = [i for i in self.items if i.id not in ids]
        self.save()
        self.changed.emit()

    def shutdown(self) -> None:
        if self.running:
            self.pause()

    # ---- worker --------------------------------------------------------
    _current_id: str | None = None
    backoff = 1.0
    _auto_retries = 0
    _announced: set = set()

    def _delay_for(self, item: QueueItem) -> tuple[float, str]:
        if self.settings.get("dl_delay_mode", "auto") == "custom":
            d = float(self.settings.get("dl_delay", 3) or 0)
            return d, f"Waiting {d:g}s (playlist delay)"
        d = auto_delay(item.playlist_size, self.backoff)
        lo, hi = auto_delay_range(item.playlist_size, self.backoff)
        key = item.subdir or "playlist"
        if key not in self._announced and (item.playlist_size >= LARGE_PLAYLIST or self.backoff > 1):
            self._announced.add(key)
            why = "Large playlist" if item.playlist_size >= LARGE_PLAYLIST else "Slowed down after a rate-limit"
            self.message.emit(f"{why} — pacing at ~{(lo + hi) / 2:.0f}s to avoid YouTube limits.")
        return d, f"Waiting {d:.1f}s (smart pacing)"

    def _next(self) -> QueueItem | None:
        with self._lock:
            return next((i for i in self.items if i.status == QUEUED), None)

    def _kill_proc(self) -> None:
        kill_tree(self._proc)

    def _run(self) -> None:
        last_was_playlist = False
        try:
            while not self._stop.is_set():
                item = self._next()
                if not item:
                    break
                if last_was_playlist and item.from_playlist:
                    delay, note = self._delay_for(item)
                    if delay > 0:
                        item.detail = note
                        self.item_updated.emit(item.id)
                        if self._stop.wait(delay):
                            break
                ok = self._download(item)
                last_was_playlist = item.from_playlist
                self.save()
                if (not ok and item.status == RATE_LIMITED
                        and self.settings.get("dl_delay_mode", "auto") == "auto"
                        and self._auto_retries < AUTO_RATE_LIMIT_RETRIES):
                    # Auto mode: cool down, then continue the rest more slowly.
                    self._auto_retries += 1
                    self.backoff = min(MAX_BACKOFF, self.backoff * 2)
                    self._announced.clear()
                    wait = COOLDOWN_SEC * self._auto_retries
                    lo, hi = auto_delay_range(item.playlist_size, self.backoff)
                    item.status, item.detail = QUEUED, f"Rate-limited - retrying after {wait:.0f}s cool-down"
                    self.item_updated.emit(item.id)
                    self.message.emit(f"YouTube asked us to slow down - waiting {wait:.0f}s, then continuing "
                                      f"at ~{(lo + hi) / 2:.0f}s between items.")
                    self.save()
                    if self._stop.wait(wait):
                        break
                    last_was_playlist = False
                    continue
                if not ok and item.status == RATE_LIMITED:
                    # Stop hammering: leave the rest queued for a later Resume.
                    with self._lock:
                        for i in self.items:
                            if i.status == QUEUED:
                                i.status, i.detail = PAUSED, "Waiting for Resume"
                    self.save()
                    self.changed.emit()
                    break
        finally:
            self._current_id = None
            self.running_changed.emit(False)
            c = self.counts()
            if not self._stop.is_set():
                self.message.emit(f"Queue finished: {c.get(DONE, 0)} done, {c.get(FAILED, 0)} failed, "
                                  f"{c.get(RATE_LIMITED, 0)} rate-limited.")

    def _download(self, item: QueueItem) -> bool:
        if item.helper:
            return self._download_helper(item)
        ytdlp = self._resolve()
        if not ytdlp:
            item.status = FAILED
            item.error = asdict(FriendlyError("missing", "yt-dlp not found",
                                              "Swale needs yt-dlp to download.",
                                              "Press 'Update yt-dlp' to install Swale's own copy.",
                                              ["update_ytdlp"]))
            self.item_updated.emit(item.id)
            self.friendly_error.emit(FriendlyError(**item.error))
            return False
        out = Path(item.out_dir).expanduser() / item.subdir if item.subdir else Path(item.out_dir).expanduser()
        out.mkdir(parents=True, exist_ok=True)
        cmd = build_command(ytdlp, item)
        self.log.emit("$ " + " ".join(cmd))
        item.status, item.detail, item.error = DOWNLOADING, "Starting...", None
        self._current_id = item.id
        self.item_updated.emit(item.id)
        env = dict(os.environ, NO_COLOR="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        tail: list[str] = []
        try:
            kw = popen_flags()
            if os.name == "posix":
                kw["start_new_session"] = True
            self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                          encoding="utf-8", errors="replace", bufsize=1, env=env, **kw)
        except OSError as e:
            item.status, item.detail = FAILED, str(e)
            self.item_updated.emit(item.id)
            return False
        last_emit = 0.0
        already = False
        for line in self._proc.stdout:  # type: ignore[union-attr]
            line = line.rstrip()
            if not line:
                continue
            if line.startswith(PROGRESS_TAG):
                parts = line.split("|")
                try:
                    item.progress = float(parts[1].strip().rstrip("%"))
                except (ValueError, IndexError):
                    pass
                speed = parts[2].strip() if len(parts) > 2 else ""
                eta = parts[3].strip() if len(parts) > 3 else ""
                item.detail = f"{speed}  ETA {eta}" if eta and eta != "NA" else speed
                now = time.monotonic()
                if now - last_emit > 0.25:
                    last_emit = now
                    self.item_updated.emit(item.id)
                continue
            tail.append(line)
            del tail[:-80]
            self.log.emit(line)
            if "has already been recorded in the archive" in line:
                already = True
            m = re.search(r"\[(?:download|ExtractAudio|Merger|ffmpeg)\] (?:Destination|Merging formats into): \"?(.+?)\"?$", line)
            if m:
                item.filename = m.group(1)
            if re.match(r"\[(ExtractAudio|Merger|EmbedThumbnail|Metadata|VideoConvertor|FixupM3u8)\]", line):
                item.status, item.progress, item.detail = CONVERTING, 100.0, "Converting..."
                self.item_updated.emit(item.id)
        rc = self._proc.wait()
        self._proc = None
        if self._stop.is_set():
            item.status, item.detail = PAUSED, "Paused (partial kept)"
            self.item_updated.emit(item.id)
            return False
        if rc == 0:
            item.status, item.progress = DONE, 100.0
            item.detail = "Already downloaded" if already else (Path(item.filename).name if item.filename else "Saved")
            self.item_updated.emit(item.id)
            return True
        fe = parse_error("\n".join(tail), rc)
        if fe.category == "unsupported" and not item.helper:
            # yt-dlp doesn't know this site: look for audio/video on the page itself.
            self.log.emit("yt-dlp doesn't support this link - looking for media on the page instead.")
            item.helper = "page"
            if self._download_helper(item, quiet_fail=True):
                return True
            item.helper = ""
        item.status, item.error, item.detail = fe.status, asdict(fe), fe.title
        self.item_updated.emit(item.id)
        self.friendly_error.emit(fe)
        return False

    # ---- native site helpers -----------------------------------------------------------
    def _download_helper(self, item: QueueItem, quiet_fail: bool = False) -> bool:
        out = Path(item.out_dir).expanduser() / item.subdir if item.subdir else Path(item.out_dir).expanduser()
        item.status, item.detail, item.error = DOWNLOADING, "Starting...", None
        self._current_id = item.id
        self.item_updated.emit(item.id)
        last = [0.0]

        def progress(pct, done, total):
            item.progress = pct if total else 0.0
            item.detail = f"{done / 1e6:.1f} MB" + (f" of {total / 1e6:.1f} MB" if total else "")
            now = time.monotonic()
            if now - last[0] > 0.25:
                last[0] = now
                self.item_updated.emit(item.id)

        try:
            path, info = site_helpers.run_helper(item.helper, item.url, out, item.kind, item.quality,
                                                 progress=progress, log=self.log.emit,
                                                 cancel=self._stop.is_set)
        except Exception as e:  # noqa: BLE001
            if self._stop.is_set():
                item.status, item.detail = PAUSED, "Paused"
                self.item_updated.emit(item.id)
                return False
            if quiet_fail:
                self.log.emit(f"No media found on the page: {e}")
                return False
            fe = FriendlyError("helper", "Couldn't download this link", str(e),
                               "Check that the link opens in your browser and is public.", [], raw=str(e))
            item.status, item.error, item.detail = FAILED, asdict(fe), fe.title
            self.item_updated.emit(item.id)
            self.friendly_error.emit(fe)
            return False
        item.title = info.title or item.title
        item.filename = str(path)
        item.status, item.progress, item.detail = DONE, 100.0, path.name
        if info.id:
            try:
                with open(archive_path(item.kind), "a", encoding="utf-8") as f:
                    f.write(f"{info.helper} {info.id}\n")
            except OSError:
                pass
        self.item_updated.emit(item.id)
        return True
